/** Explicit supplier-payment delivery. Never called by the operational sync engine. */
import { z } from 'zod';
import { ApiError, type AuthClient } from '../auth/client';
import { canonical } from '../db/repository';
import type { SqlConnection } from '../db/sql';
import { uuid, type StoreIdentity } from '../protocol';
import type { FinancialCommandClient } from './command-client';
import type { FinancialEvidence } from './evidence-store';
import { financialUUIDResult, parseFinancialUUIDEnvelope, parseFinancialUUIDResponse } from './uuid-commands';

export const deliveryMigration = `
CREATE TABLE financial_attempts(
  operation_id TEXT PRIMARY KEY REFERENCES financial_delivery(operation_id),
  command_hash TEXT NOT NULL,
  revision INTEGER NOT NULL CHECK(revision>0),
  lease_until INTEGER NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('sending','checking','unknown','unavailable','missing','review','blocked','accepted','rejected')),
  reason TEXT NOT NULL, receipt TEXT,
  CHECK ((state IN ('sending','checking')) = (lease_until>0))
);
CREATE TRIGGER financial_attempt_retained BEFORE DELETE ON financial_attempts BEGIN SELECT RAISE(ABORT,'retain_financial_attempt'); END;
CREATE TRIGGER financial_attempt_final BEFORE UPDATE ON financial_attempts
WHEN OLD.state IN ('accepted','rejected') OR OLD.operation_id!=NEW.operation_id OR OLD.command_hash!=NEW.command_hash
BEGIN SELECT RAISE(ABORT,'immutable_financial_result'); END;
PRAGMA user_version=2;`;

type Receipt = z.infer<typeof financialUUIDResult>;
type Status = 'sending'|'checking'|'unknown'|'unavailable'|'missing'|'review'|'blocked'|'accepted'|'rejected';
interface Attempt {
  command_hash: string; revision: number; lease_until: number; state: Status; reason: string; receipt: string | null;
}
interface Outcome { status: Status; reason: string; receipt?: Receipt }
const selection = z.strictObject({ operationId: uuid, commandHash: z.string().length(64).regex(/^[a-f0-9]+$/) });
export type Selection = z.infer<typeof selection>;
type Transaction = <T>(work: (tx: SqlConnection) => Promise<T>) => Promise<T>;

function outcome(receipt: Receipt): Outcome {
  const status = receipt.code === 'idempotency_mismatch' ? 'review' :
    receipt.outcome === 'accepted' || receipt.outcome === 'replayed' ? 'accepted' :
    receipt.outcome === 'dependency_blocked' ? 'blocked' :
    receipt.outcome === 'retry_later' ? 'unavailable' : 'rejected';
  return {status, reason:receipt.code, receipt};
}

export async function attemptFor(tx: SqlConnection, id: string, hash: string) {
  const row = await tx.first<Attempt>('SELECT * FROM financial_attempts WHERE operation_id=?', [id]);
  if (!row) return null;
  const receipt = row.receipt === null ? undefined : financialUUIDResult.parse(JSON.parse(row.receipt));
  if (row.command_hash !== hash || !Number.isSafeInteger(row.revision) || row.revision < 1 ||
      (receipt ? receipt.command_hash !== hash || receipt.operation_id !== id ||
        outcome(receipt).status !== row.state || receipt.code !== row.reason :
        ['accepted','rejected','blocked'].includes(row.state))) throw new Error('financial_evidence_review_required');
  return {status:row.state, reason:row.reason, receipt, revision:row.revision, leaseUntil:row.lease_until};
}

function failure(error: unknown, checking: boolean): Outcome {
  if (error instanceof ApiError) {
    if (checking && error.status === 404 && error.code === 'operation_not_found') {
      return {status:'missing', reason:'operation_not_found'};
    }
    if (['financial_receipt_review_required','foreign_actor','foreign_device','foreign_environment','financial_command_identity_mismatch'].includes(error.code)) {
      return {status:'review', reason:'identity_or_proof_mismatch'};
    }
    return {status:'unavailable', reason:'authority_or_service_unavailable'};
  }
  if (error instanceof z.ZodError || error instanceof Error && /mismatch|original_hash|too_large|cache_policy/.test(error.message)) {
    return {status:'review', reason:'response_mismatch'};
  }
  return {status:'unknown', reason:'no_verified_response'};
}

export interface DeliveryPorts {
  client: FinancialCommandClient;
  authority: Pick<AuthClient,'readFinancialCommandCapabilities'>;
  allowSubmission?: boolean;
  allowRecovery?: boolean;
}

// Each instance is fenced to the storage generation in which it was created.
export class FinancialDelivery {
  constructor(private ports: DeliveryPorts, private identity: StoreIdentity, private transaction: Transaction,
    private read: (tx: SqlConnection, id: string) => Promise<FinancialEvidence>, private now: () => number) {}

  async submitConfirmed(items: Selection[], confirmed: boolean) {
    if (confirmed !== true || this.ports.allowSubmission !== true || this.ports.allowRecovery !== true) {
      throw new Error('financial_submission_disabled_or_unconfirmed');
    }
    return this.run(z.array(selection).min(1).max(20).parse(items), false);
  }
  async recover(item: Selection) {
    if (this.ports.allowRecovery !== true) throw new Error('financial_recovery_disabled');
    return this.run([selection.parse(item)], true);
  }

  private async run(items: Selection[], checking: boolean) {
    const hashes = Object.fromEntries(items.map(item => [item.operationId,item.commandHash]));
    const {client, authority} = this.ports;
    const intent = checking ? 'checking' : 'sending';
    // Commit the claim before discovery or HTTP. Expired claims allow only
    // status checks. A late reply cannot overwrite a newer attempt.
    const {envelope, revisions} = await this.transaction(async tx => {
      const operations = [];
      const revisions = new Map<string,number>();
      for (const {operationId:id, commandHash:hash} of items) {
        const saved = await this.read(tx,id);
        if (saved.commandHash !== hash) throw new Error('financial_original_hash_required');
        const prior = await attemptFor(tx,id,hash);
        if (prior && prior.leaseUntil > this.now()) throw new Error('financial_delivery_busy');
        if (prior?.status === 'accepted' || prior?.status === 'rejected') throw new Error('financial_delivery_terminal');
        if (checking ? !prior : prior && prior.status !== 'missing') throw new Error('financial_status_check_required');
        if (!checking) {
          for (const parent of saved.operation.depends_on) {
            const dependency = await this.read(tx,parent);
            if (dependency.status !== 'accepted') throw new Error('financial_dependency_blocked');
          }
          if (saved.operation.supersedes_operation_id) {
            const original = await this.read(tx,saved.operation.supersedes_operation_id);
            if (original.status !== 'rejected') throw new Error('financial_unresolved_original');
          }
        }
        const revision = (prior?.revision ?? 0) + 1;
        await tx.run(`INSERT INTO financial_attempts VALUES(?,?,?,?,?,?,NULL)
          ON CONFLICT(operation_id) DO UPDATE SET revision=excluded.revision,lease_until=excluded.lease_until,
          state=excluded.state,reason=excluded.reason,receipt=NULL`, [id,hash,revision,this.now()+120000,intent,intent]);
        revisions.set(id,revision);
        operations.push(saved.operation);
      }
      return {envelope:parseFinancialUUIDEnvelope({financial_protocol_version:1, deployment_id:this.identity.deploymentId,
        device_id:this.identity.deviceId, operations},this.identity), revisions};
    });
    const current = () => this.transaction(async tx => {
      for (const [id,revision] of revisions) {
        const row = await attemptFor(tx,id,hashes[id]!);
        if (row?.revision !== revision || row.status !== intent || row.leaseUntil <= this.now()) throw new Error('financial_delivery_lease_lost');
      }
    });

    const results = new Map<string,Outcome>();
    let queryingStatus = false;
    try {
      const caps = await authority.readFinancialCommandCapabilities(this.identity);
      if (caps.actor_id !== this.identity.actorId || caps.deployment_id !== this.identity.deploymentId ||
          caps.device_id !== this.identity.deviceId) throw new Error('financial_command_identity_mismatch');
      if (caps.status_recovery_enabled !== true || !checking && (caps.submission_enabled !== true ||
          !caps.commands.includes('inventory.supplier_payment.record'))) throw new ApiError(403,'permission_denied');
      await current();
      queryingStatus = checking;
      const response = checking ? await client.recover(items[0]!.operationId,items[0]!.commandHash) :
        await client.submit(envelope,hashes,current);
      for (const receipt of parseFinancialUUIDResponse(response,{identity:this.identity,commandHashes:hashes}).results) {
        results.set(receipt.operation_id,outcome(receipt));
      }
    } catch (error) {
      // A batch may have committed partially. Resolve each original separately.
      for (const id of revisions.keys()) results.set(id,failure(error,queryingStatus));
    }
    return this.transaction(async tx => {
      const applied = [];
      for (const [id,revision] of revisions) {
        const result = results.get(id)!;
        const update = await tx.run(`UPDATE financial_attempts SET state=?, reason=?, receipt=?, lease_until=0
          WHERE operation_id=? AND revision=? AND state=? AND command_hash=?`,
          [result.status,result.reason,result.receipt ? canonical(result.receipt) : null,id,revision,intent,hashes[id]!]);
        if (update.changes !== 1) throw new Error('financial_delivery_lease_lost');
        applied.push({operationId:id,...result});
      }
      return applied;
    });
  }
}

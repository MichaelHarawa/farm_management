/** Explicit, online-only read. No database, scheduling, upload or offline grant. */
import type { z } from 'zod';
import { Decimal } from 'decimal.js';
import type { FinancialReferenceReader } from './reference-client';
import { financialUUIDOperation } from './uuid-commands';
import { parseInvoiceReferenceDetail } from './invoice-references';
import type { AuthClient } from '../auth/client';
import type { MobileAccessBinding } from './storage-transport';
import { canonical } from '../db/repository';
import { byteLength } from '../sync/protocol';
import { packBootstrap, packContinuation } from './reference-paths';
import { parseReferencePackManifest, parseReferencePackDelta, referencePackEntity, referencePackManifest,
  referencePackPage, verifyReferencePackPages } from './reference-pack';

type Row = z.infer<typeof referencePackEntity>;
type Reader = Pick<AuthClient,'readReferencePack'>;
type Binding = MobileAccessBinding & {streamEpoch:string};
const limit = 2097152;

/** Only return a result after a fully verified snapshot and a complete bounded
 * catch-up. The caller must discard it on exit, loss of access or connectivity. */
export class ReferencePackReader {
  private closed = false;
  private busy = false;
  private readonly expected: Readonly<Binding>;
  constructor(private auth: Reader, expected: Binding, private hash: (text:string)=>Promise<string>,
    private isCurrent: ()=>boolean, private enabled = false) {
    this.expected = Object.freeze({...expected});
  }
  close() { this.closed = true; }
  private check() {
    if (!this.enabled || this.closed || !this.isCurrent()) throw new Error('reference_pack_access_required');
  }

  async download() {
    this.check();
    if (this.busy) throw new Error('reference_pack_busy');
    this.busy = true;
    try { return await this.readComplete(); }
    finally { this.busy = false; }
  }

  /** Check an existing capture without editing or submitting it. Original
   * invoice amounts do not establish today's outstanding or available cash. */
  async paymentParents(value: unknown, reader: Pick<FinancialReferenceReader,'invoiceDetail'>) {
    this.check();
    const operation = financialUUIDOperation.parse(value);
    const {rows,watermark} = await this.download();
    this.check();
    const {actorId,deviceId,deploymentId} = this.expected;
    const identity = {actorId,deviceId,deploymentId};
    const invoices = new Map(rows.flatMap(row => row.entity_type === 'finance.invoice_reference' ?
      [[row.payload.invoice.invoice_group_id,row.payload.invoice] as const] : []));
    const funding = new Map(rows.flatMap(row => row.entity_type === 'finance.funding_selection' ?
      [[row.payload.reference.reference_id,row.payload] as const] : []));
    const selected = new Set<string>();
    const details = [];
    let total = new Decimal(0);
    for (const invoice of operation.payload.invoices) {
      const id = invoice.invoice_group_id;
      const parent = invoices.get(id);
      if (selected.has(id) || !parent || parent.invoice_version !== invoice.invoice_version) {
        throw new Error('invoice_parent_changed_retain_original');
      }
      selected.add(id);
      const lines = new Set<number>();
      let allocated = new Decimal(0);
      for (const line of invoice.lines) {
        if (lines.has(line.invoice_line_index) || line.invoice_line_index >= parent.line_count) {
          throw new Error('invoice_line_unavailable_retain_original');
        }
        lines.add(line.invoice_line_index);
        let sum = new Decimal(0);
        for (const split of line.funding_allocations) {
          const source = funding.get(split.funding_source);
          if (!source?.available || source.reference.reference_version !== split.funding_version) {
            throw new Error('funding_parent_changed_retain_original');
          }
          sum = sum.plus(split.amount);
        }
        if (!sum.equals(line.amount)) throw new Error('funding_total_mismatch_retain_original');
        allocated = allocated.plus(sum);
      }
      if (!allocated.equals(invoice.total_payment_amount)) throw new Error('invoice_total_mismatch_retain_original');
      total = total.plus(allocated);
      this.check();
      const raw = await reader.invoiceDetail(id,invoice.invoice_version);
      this.check();
      const detail = parseInvoiceReferenceDetail(raw,{identity,invoiceId:id,invoiceVersion:invoice.invoice_version});
      if (canonical(detail.invoice) !== canonical(parent)) throw new Error('invoice_parent_changed_retain_original');
      details.push(detail);
    }
    if (!total.equals(operation.payload.total_payment_amount)) throw new Error('payment_total_mismatch_retain_original');
    return {details,watermark};
  }

  private async readComplete() {
    const {actorId,deviceId,deploymentId,streamEpoch,sessionId} = this.expected;
    const identity = {actorId,deviceId,deploymentId};
    let pages = 0;
    const read = async (path:string) => {
      this.check();
      if (++pages > 256) throw new Error('reference_pack_page_budget');
      const {binding,response} = await this.auth.readReferencePack(path,identity);
      this.check();
      if (binding.actorId !== actorId || binding.deviceId !== deviceId || binding.deploymentId !== deploymentId ||
          binding.sessionId !== sessionId) throw new Error('reference_pack_session_changed');
      return response;
    };
    const first = referencePackManifest.parse(await read(packBootstrap));
    const expected = {identity, epoch:streamEpoch, scopeRevision:first.scope_revision};
    const manifest = parseReferencePackManifest(first,expected);
    const staging = [];
    let cursor:string|null = manifest.next_page_cursor;
    let bytes = 0;
    for (const descriptor of manifest.manifest) {
      if (!cursor) throw new Error('reference_pack_missing_page');
      const page = referencePackPage.parse(await read(packContinuation(cursor,manifest.snapshot_id)));
      bytes += byteLength(canonical(page.entities));
      if (page.page !== descriptor.page || page.snapshot_id !== manifest.snapshot_id ||
          page.scope_revision !== expected.scopeRevision || page.actor_id !== actorId ||
          page.device_id !== deviceId || page.deployment_id !== deploymentId || page.stream_epoch !== streamEpoch ||
          bytes > limit + manifest.manifest.length) throw new Error('reference_pack_invalid_page');
      staging.push(page);
      cursor = page.next_page_cursor;
    }
    const snapshot = await verifyReferencePackPages(manifest,staging,expected,this.hash);
    this.check();
    const rows = new Map(snapshot.rows.map(row=>[row.entity_uuid,row]));
    let after = manifest.watermark;
    let upper:string|undefined;
    let continuation:{id:string; index:number}|null = null;
    const finished = new Set<string>();
    cursor = snapshot.deltaCursor;
    for (;;) {
      const delta = parseReferencePackDelta(await read(packContinuation(cursor)),expected,after);
      upper ??= delta.run_watermark;
      if (delta.run_watermark !== upper || !delta.run_complete && (!delta.fragments.length || delta.next_cursor === cursor)) {
        throw new Error('reference_pack_invalid_continuation');
      }
      for (const group of delta.fragments) {
        if (finished.has(group.transaction_id) || (continuation ?
            group.transaction_id !== continuation.id || group.fragment_index !== continuation.index :
            group.fragment_index !== 0)) throw new Error('reference_pack_fragment_gap');
        if (group.fragment_final) finished.add(group.transaction_id);
        continuation = group.fragment_final ? null : {id:group.transaction_id,index:group.fragment_index+1};
      }
      for (const change of delta.changes) {
        const {entity_uuid:id,entity_type:type,revision} = change;
        const previous = rows.get(id);
        if ((previous && previous.entity_type !== type) || BigInt(revision) !== BigInt(previous?.revision ?? '0')+1n) {
          throw new Error('reference_pack_revision_gap');
        }
        if (change.kind === 'tombstone') rows.delete(id);
        else rows.set(id,referencePackEntity.parse({entity_uuid:id,entity_type:type,revision,payload:change.payload}));
        after = change.sequence;
      }
      if (rows.size > 1100 || byteLength(canonical([...rows.values()])) > limit) throw new Error('reference_pack_size_limit');
      if (delta.run_complete) {
        if (continuation) throw new Error('reference_pack_fragment_gap');
        const result: Row[] = [...rows.values()];
        const parents = result.map(row=>row.entity_type === 'finance.invoice_reference' ?
          row.payload.invoice.invoice_group_id : row.payload.reference.reference_id);
        if (new Set(parents).size !== parents.length) throw new Error('reference_pack_duplicate_parent');
        this.check();
        return {rows:result,watermark:upper,scopeRevision:expected.scopeRevision,serverTime:delta.server_time,pages};
      }
      cursor = delta.next_cursor;
    }
  }
}

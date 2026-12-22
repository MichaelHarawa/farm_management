/** Prompt 04 boundary-build diagnostic only. Online, explicit, no database, queue, cache or upload.
 * The result lives in screen memory and must be dropped on background, account change or exit. */
import { ZodError, type z } from 'zod';
import { ApiError, IncompleteResponseBody, type AuthClient } from '../auth/client';
import { canonical } from '../db/repository';
import { byteLength } from '../sync/protocol';
import type { StoreIdentity } from '../protocol';
import { ReferencePackReader } from '../finance/reference-pack-client';
import type { referencePackEntity } from '../finance/reference-pack';

type Row = z.infer<typeof referencePackEntity>;
type Client = Pick<AuthClient, 'currentBinding' | 'readReferencePack'>;

export interface ReferenceSummary { kind: 'funding' | 'invoice'; id: string; title: string; detail: string; version: string }
export interface ReferenceCheckResult {
  rows: ReferenceSummary[]; rowCount: number; requests: number; canonicalBytes: number;
  watermark: string; scopeRevision: string; serverTime: string;
}

export function summarizeReferenceRows(rows: readonly Row[]): ReferenceSummary[] {
  return rows.map((row): ReferenceSummary => {
    if (row.entity_type === 'finance.funding_selection') {
      const { reference, available } = row.payload;
      return { kind: 'funding', id: reference.reference_id, title: reference.label,
        detail: `${reference.source_type} • ${reference.currency} • ${available ? 'available for selection' : 'withdrawn'} • not a cash balance`,
        version: reference.reference_version.slice(0, 12) };
    }
    const { invoice } = row.payload;
    return { kind: 'invoice', id: invoice.invoice_group_id, title: `${invoice.supplier} • ${invoice.invoice_reference}`,
      detail: `${invoice.purchase_date} • original ${invoice.currency} ${invoice.original_total_purchase_cost} • ${invoice.line_count} lines • not current outstanding`,
      version: invoice.invoice_version.slice(0, 12) };
  }).sort((a, b) => a.kind.localeCompare(b.kind) || a.title.localeCompare(b.title) || a.id.localeCompare(b.id));
}

/** Full bootstrap, every page and a complete change run, or nothing. `interruptAfter`
 * closes the reader after that many responses to prove no partial snapshot is shown. */
export async function runReferenceCheck(client: Client, identity: StoreIdentity, streamEpoch: string,
  hash: (text: string) => Promise<string>, isCurrent: () => boolean, enabled: boolean,
  interruptAfter?: number): Promise<ReferenceCheckResult> {
  if (!enabled || !isCurrent()) throw new Error('reference_pack_access_required');
  const binding = await client.currentBinding(identity);
  let requests = 0;
  let reader: ReferencePackReader | null = null;
  const counted: Pick<AuthClient, 'readReferencePack'> = {
    async readReferencePack(path, bound) {
      requests++;
      const value = await client.readReferencePack(path, bound);
      if (interruptAfter !== undefined && requests >= interruptAfter) reader?.close();
      return value;
    },
  };
  reader = new ReferencePackReader(counted, { ...binding, streamEpoch }, hash, isCurrent, enabled);
  try {
    const result = await reader.download();
    return { rows: summarizeReferenceRows(result.rows), rowCount: result.rows.length, requests,
      canonicalBytes: byteLength(canonical(result.rows)), watermark: result.watermark,
      scopeRevision: result.scopeRevision, serverTime: result.serverTime };
  } finally { reader.close(); }
}

export function referenceCheckMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 403) return `The server refused finance references for this account or device (HTTP 403, ${error.code}). A current finance role is required. Nothing was downloaded.`;
    if (error.status === 503) return 'Finance reference downloads are switched off on this server (HTTP 503). Nothing was downloaded.';
    if (error.status === 409 || error.status === 410) return `References changed or the download expired (HTTP ${error.status}). Nothing partial is shown; start again.`;
    return `Finance reference download did not complete (HTTP ${error.status}). Nothing partial is shown.`;
  }
  if (error instanceof Error && error.message === 'reference_pack_access_required') {
    return 'Download stopped because access changed, the app left the foreground or the check was interrupted. Nothing partial is shown; start again from the beginning.';
  }
  if (error instanceof IncompleteResponseBody) {
    return `A server response arrived incomplete (response_body_incomplete: received ${error.received} of ` +
      `${error.declared ?? 'an unreadable number of'} declared bytes, ${error.opens ? 'starts' : 'does not start'} with { and ` +
      `${error.closes ? 'ends' : 'does not end'} with }). Nothing partial is shown.`;
  }
  const code = referenceFailureCode(error);
  if (code) return `The download failed verification (${code}). Nothing partial is shown.`;
  const kind = error instanceof Error && /^[A-Za-z]{1,40}$/.test(error.name) ? ` (${error.name})` : '';
  return `Finance reference download did not complete${kind}. Check the connection and sign-in. Nothing partial is shown.`;
}

/** Fixed snake_case internal codes, or a schema error's type and field path. Never raw response or message text. */
export function referenceFailureCode(error: unknown): string | null {
  if (!(error instanceof Error)) return null;
  if (/^[a-z][a-z0-9]*(_[a-z0-9]+){1,12}$/.test(error.message) && error.message.length <= 80) return error.message;
  if (error instanceof ZodError) {
    const issue = error.issues[0];
    const path = (issue?.path ?? []).filter(part => typeof part === 'number' || /^[a-z0-9_]{1,40}$/.test(String(part)))
      .slice(0, 6).join('.');
    return `schema ${/^[a-z_]{1,40}$/.test(String(issue?.code)) ? issue!.code : 'invalid'} at ${path || 'root'}`;
  }
  return null;
}

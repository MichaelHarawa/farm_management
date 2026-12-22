import { tokenPairSchema, type StoreIdentity } from '../protocol';
import { byteLength } from '../sync/protocol';
import { isFinancialReferencePath, isReferencePackPath } from '../finance/reference-paths';
import { financialStorageGrantPath, financialStorageOptions, mobileAccessBinding, type MobileAccessBinding } from '../finance/storage-transport';
import { financialCommandRoot, financialCommandIdentity, financialCommandOptions, financialCommandResponseBytes,
  financialCommandStatusPath, financialCommandCapabilitiesPath, isFinancialCommandRequest } from '../finance/command-transport';
import { parseFinancialUUIDEnvelope } from '../finance/uuid-commands';
import { parseFinancialCommandCapabilities } from '../finance/command-capabilities';

export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, readonly retryAfterMs = 0) { super(code); }
}
export interface Credentials { refresh: string; rotation: 'ready' | 'in_flight' | 'reauthenticate' }
export interface CredentialStore {
  read(): Promise<Credentials | null>;
  write(value: Credentials, isCurrent?: () => boolean): Promise<void>;
}
export type TransportOptions = { readonly financialReferences: 1 } | { readonly financialStorage: 1; readonly requestId: string } |
  { readonly financialCommands: 1 } | { readonly financialReferencePack: 1 };
export type Transport = (path: string, body?: unknown, access?: string, options?: TransportOptions) => Promise<unknown>;
export interface FinancialBoundHTTPRead { response: unknown; binding: MobileAccessBinding }
export type FinancialStorageHTTPRead = FinancialBoundHTTPRead;

// Access JWTs live only in memory. Durable rotation intent closes the crash/lost-response gap.
export class AuthClient {
  private access: string | null = null;
  private flight: Promise<void> | null = null;
  private denial: Promise<void> | null = null;
  private generation = 0;
  private locked = false;
  constructor(private transport: Transport, private credentials: CredentialStore, private onDenied: () => Promise<void>) {}

  setAccess(token: string) {
    if (this.locked) throw new ApiError(401, 'session_locked');
    this.access = token;
  }
  lock() { this.generation++; this.access = null; this.locked = true; }
  private deny() {
    if (!this.denial) { this.lock(); this.denial = this.onDenied(); }
    return this.denial;
  }
  async refresh(): Promise<void> {
    if (this.locked) throw new ApiError(401, 'session_locked');
    if (this.flight) return this.flight;
    const generation = this.generation;
    const isCurrent = () => generation === this.generation && !this.locked;
    const requireCurrent = () => { if (!isCurrent()) throw new ApiError(401, 'session_locked'); };
    this.flight = (async () => {
      const stored = await this.credentials.read();
      requireCurrent();
      if (!stored || stored.rotation !== 'ready') {
        await this.deny();
        throw new ApiError(401, 'sign_in_required');
      }
      // Write BEFORE sending. After a process death, never retry a possibly consumed refresh token.
      await this.credentials.write({ ...stored, rotation: 'in_flight' }, isCurrent);
      requireCurrent();
      try {
        const pair = tokenPairSchema.parse(await this.transport('/auth/refresh', { refresh: stored.refresh }));
        requireCurrent();
        await this.credentials.write({ refresh: pair.refresh, rotation: 'ready' }, isCurrent);
        requireCurrent();
        this.access = pair.access;
      } catch {
        // A locked client's late response cannot replace credentials from a
        // newer login or invoke its old session's denial callback.
        requireCurrent();
        this.access = null;
        // No token/content/logging in errors; no replay loop on transport ambiguity.
        try { await this.credentials.write({ refresh: '', rotation: 'reauthenticate' }, isCurrent); }
        finally { if (isCurrent()) await this.deny(); }
        throw new ApiError(401, 'sign_in_required');
      }
    })().finally(() => { this.flight = null; });
    return this.flight;
  }

  async read(path: '/auth/me' | '/mobile-sync/capabilities'): Promise<unknown> {
    return this.request(path);
  }
  async request(path: string, body?: unknown): Promise<unknown> {
    if (this.locked) throw new ApiError(401, 'session_locked');
    if (!['/auth/me', '/mobile-sync/capabilities','/mobile-sync/bootstrap','/mobile-sync/push','/mobile-sync/poultry-online'].includes(path) &&
      !/^\/mobile-sync\/(?:bootstrap\/[0-9a-f-]{36}\/pages\?cursor=[A-Za-z0-9%_.~-]+|changes\?cursor=[A-Za-z0-9%_.~-]+&limit=\d+|operations\/[0-9a-f-]{36})$/.test(path)) throw new ApiError(403, 'route_unavailable');
    if (path.length > 50000) throw new ApiError(400,'invalid_cursor');
    return this.authorizedRequest(path, body);
  }

  /** Explicit foreground read surface. Generic request() still blocks finance. */
  async readFinancialReference(path: string): Promise<unknown> {
    if (this.locked) throw new ApiError(401, 'session_locked');
    if (!isFinancialReferencePath(path)) throw new ApiError(403, 'route_unavailable');
    return this.authorizedRequest(path, undefined, { financialReferences: 1 });
  }

  /** Claims of the in-memory access token that the next bound read will send.
   * No network request unless the token must first be rotated. Never returns the token. */
  async currentBinding(identity: StoreIdentity): Promise<MobileAccessBinding> {
    if (this.locked) throw new ApiError(401, 'session_locked');
    const expected = financialCommandIdentity.parse(identity);
    if (!this.access) await this.refresh();
    let binding: MobileAccessBinding;
    try { binding = mobileAccessBinding(this.access ?? ''); }
    catch { throw new ApiError(401, 'financial_storage_bound_access_required'); }
    if (binding.actorId !== expected.actorId || binding.deviceId !== expected.deviceId ||
        binding.deploymentId !== expected.deploymentId) throw new ApiError(403, 'financial_command_identity_mismatch');
    return binding;
  }

  async readReferencePack(path: string, identity: StoreIdentity): Promise<FinancialBoundHTTPRead> {
    if (!isReferencePackPath(path)) throw new ApiError(403, 'route_unavailable');
    return await this.authorizedRequest(path, undefined, {financialReferencePack:1},
      financialCommandIdentity.parse(identity)) as FinancialBoundHTTPRead;
  }

  /** Fresh explicit GET only. Generic request() and reference reads still block this path. */
  async readFinancialStorageGrant(requestId: string): Promise<FinancialStorageHTTPRead> {
    const options = financialStorageOptions.parse({ financialStorage: 1, requestId });
    return await this.authorizedRequest(financialStorageGrantPath, undefined, options) as FinancialStorageHTTPRead;
  }

  /** Explicit only; no screen, queue, reconnect or auto-sync calls this method. */
  async submitFinancialCommands(value: unknown, identity: StoreIdentity): Promise<FinancialBoundHTTPRead> {
    const expected = Object.freeze(financialCommandIdentity.parse(identity));
    const envelope = parseFinancialUUIDEnvelope(value, expected); // Deep copy BEFORE refresh/await.
    return await this.authorizedRequest(financialCommandRoot, envelope, { financialCommands: 1 }, expected) as FinancialBoundHTTPRead;
  }

  async recoverFinancialCommand(operationId: string, identity: StoreIdentity): Promise<FinancialBoundHTTPRead> {
    const expected = Object.freeze(financialCommandIdentity.parse(identity));
    return await this.authorizedRequest(financialCommandStatusPath(operationId), undefined,
      { financialCommands: 1 }, expected) as FinancialBoundHTTPRead;
  }

  /** Foreground discovery only. Never caches a role or enables a native scheduler. */
  async readFinancialCommandCapabilities(identity: StoreIdentity) {
    const expected = Object.freeze(financialCommandIdentity.parse(identity));
    const value = await this.authorizedRequest(financialCommandCapabilitiesPath, undefined,
      { financialCommands: 1 }, expected) as FinancialBoundHTTPRead;
    return parseFinancialCommandCapabilities(value.response, value.binding, expected);
  }

  private async authorizedRequest(path: string, body?: unknown, options?: TransportOptions, expected?: StoreIdentity): Promise<unknown> {
    if (this.locked) throw new ApiError(401, 'session_locked');
    const generation = this.generation;
    const send = async (access: string | null) => {
      let binding: MobileAccessBinding | undefined;
      if (options && ('financialStorage' in options || 'financialCommands' in options || 'financialReferencePack' in options)) {
        try { binding = mobileAccessBinding(access ?? ''); }
        catch { throw new ApiError(401, 'financialCommands' in options ? 'financial_command_bound_access_required' : 'financial_storage_bound_access_required'); }
        if (expected && (binding.actorId !== expected.actorId || binding.deviceId !== expected.deviceId ||
            binding.deploymentId !== expected.deploymentId)) throw new ApiError(403, 'financial_command_identity_mismatch');
      }
      const response = options ? await this.transport(path, options && 'financialCommands' in options ? body : undefined, access ?? undefined, options) :
        await this.transport(path, body, access ?? undefined);
      return binding ? { response, binding } : response;
    };
    if (!this.access) await this.refresh();
    const sent = this.access;
    try {
      const result = await send(sent);
      if (generation !== this.generation) throw new ApiError(401, 'session_locked');
      return result;
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      if (generation !== this.generation) throw new ApiError(401, 'session_locked');
      if (error.status === 403) { await this.deny(); throw error; }
      if (error.status !== 401) throw error;
      if (this.access === sent) await this.refresh();
      // A finance batch can fail authorization AFTER earlier commands
      // committed. Rotate for recovery, but never replay a payment here.
      if (path === financialCommandRoot && body !== undefined) throw error;
      // Read and operational requests may retry once after rotation.
      try {
        const result = await send(this.access);
        if (generation !== this.generation) throw new ApiError(401, 'session_locked');
        return result;
      }
      catch (retryError) {
        if (generation !== this.generation) throw new ApiError(401, 'session_locked');
        if (retryError instanceof ApiError && [401, 403].includes(retryError.status)) {
          await this.deny();
        }
        throw retryError;
      }
    }
  }
}

/** Sizes and framing only (never body content), so an incomplete download can be diagnosed safely. */
export class IncompleteResponseBody extends Error {
  constructor(readonly received: number, readonly declared: number | null, readonly opens: boolean, readonly closes: boolean) {
    super('response_body_incomplete');
  }
}

export function httpTransport(base: string, poultryVersion: 1|2 = 1): Transport {
  return async (path, body, access, options) => {
    const financial = options !== undefined;
    const storage = options && typeof options === 'object' && 'financialStorage' in options;
    const reference = options && typeof options === 'object' && 'financialReferences' in options;
    const pack = options && typeof options === 'object' && 'financialReferencePack' in options;
    const command = options && typeof options === 'object' && 'financialCommands' in options;
    if (financial && (pack ? options.financialReferencePack !== 1 || Object.keys(options).length !== 1 ||
      body !== undefined || !isReferencePackPath(path) : command ? !financialCommandOptions.safeParse(options).success || !isFinancialCommandRequest(path, body) :
      body !== undefined || (storage ? !financialStorageOptions.safeParse(options).success || path !== financialStorageGrantPath :
        !reference || Object.keys(options).length !== 1 || options.financialReferences !== 1 || !isFinancialReferencePath(path)))) {
      throw new ApiError(403, 'route_unavailable');
    }
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 30_000);
    try {
      const response = await fetch(`${base}${path}`, { method: body === undefined ? 'GET' : 'POST',
        ...(financial ? { cache: 'no-store' } : {}),
        signal: controller.signal, redirect: 'error', headers: { 'Content-Type': 'application/json',
          ...(pack ? { 'X-Mobile-Finance-Version':'1', 'X-Mobile-Finance-Reference-Pack-Version':'1', 'Cache-Control':'no-store' } :
            storage ? { 'X-Mobile-Finance-Version': '1', 'X-Mobile-Finance-Storage-Version': '1',
            'X-Mobile-Finance-Storage-Request': options.requestId, 'Cache-Control': 'no-store' } :
            command ? { 'X-Mobile-Finance-Version': '1', 'X-Mobile-Finance-Command-Version': '2', 'Cache-Control': 'no-store' } :
            financial ? { 'X-Mobile-Finance-Version': '1', 'X-Mobile-Finance-References-Version': '1', 'Cache-Control': 'no-store' } :
            poultryVersion === 2 ? { 'X-Mobile-Poultry-Version': '2' } : {}), ...(access ? { Authorization: `Bearer ${access}` } : {}) },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }) });
      if (!response.ok) {
        // Deliberately do not echo arbitrary server error text, request bodies or JWTs.
        let code = response.status === 503 ? 'mobile_backend_not_ready' : `request_${response.status}`;
        const errorText = await response.text();
        if (errorText.length < 8192) {
          try { const supplied = JSON.parse(errorText).code;
            if (['resync_required','scope_reset_required','snapshot_not_found','snapshot_pack_mismatch','snapshot_limit','operation_not_found','unsupported_protocol'].includes(supplied)) code = supplied;
            if (pack && ['financial_bridge_disabled', 'financial_reference_pack_scope_changed', 'financial_reference_pack_changed',
              'financial_reference_pack_expired', 'financial_reference_pack_not_prepared', 'financial_reference_pack_limit',
              'financial_reference_pack_review_required', 'invalid_cursor', 'permission_denied'].includes(supplied)) code = supplied;
            if (reference && ['financial_reference_reads_disabled', 'funding_catalog_not_prepared', 'funding_catalog_changed',
              'funding_catalog_limit', 'funding_reference_review_required', 'financial_reference_scope_changed',
              'invoice_reference_unavailable', 'invoice_reference_changed', 'invoice_catalog_changed',
              'invoice_reference_limit', 'invoice_reference_review_required', 'invoice_reference_scope_changed'].includes(supplied)) code = supplied;
            if (storage && ['financial_bridge_disabled', 'financial_storage_scope_changed', 'device_revoked', 'permission_denied',
              'device_required', 'foreign_actor', 'malformed_request', 'retry_later'].includes(supplied)) code = supplied;
            if (command && ['financial_bridge_disabled', 'financial_response_unavailable', 'financial_receipt_review_required',
              'device_revoked', 'device_required', 'foreign_actor', 'foreign_device', 'foreign_environment',
              'permission_denied', 'malformed_request', 'request_too_large', 'retry_later'].includes(supplied)) code = supplied;
          } catch { /* Only allowlisted codes, never arbitrary error content. */ }
        }
        const retry = response.headers.get('Retry-After');
        const retryAfterMs = retry && /^\d+$/.test(retry) ? Math.min(Number(retry)*1000,86400000) :
          retry && Number.isFinite(Date.parse(retry)) ? Math.max(0,Math.min(Date.parse(retry)-Date.now(),86400000)) : 0;
        throw new ApiError(response.status,code,retryAfterMs);
      }
      if (response.status === 204) return null;
      const maximum = storage ? 8192 : pack ? 131072 : command ? financialCommandResponseBytes : 1024*1024;
      if ((storage || command || pack) && !/(?:^|,)\s*no-store\s*(?:,|$)/i.test(response.headers.get('Cache-Control') ?? '')) {
        throw new Error(pack ? 'financial_pack_cache_policy_required' : command ? 'financial_command_cache_policy_required' : 'financial_storage_cache_policy_required');
      }
      if (Number(response.headers.get('Content-Length')) > maximum) throw new Error('response_too_large');
      const text = await response.text();
      // Expo's native fetch discards a buffered body when the JS response is garbage-collected, so `response`
      // must stay referenced until the text arrives (the length check below does that). A body that does not
      // match its declared, unencoded length is incomplete and is never parsed into partial data.
      const received = byteLength(text), declared = response.headers.get('Content-Length');
      if (received > maximum) throw new Error('response_too_large');
      if (declared !== null && !response.headers.has('Content-Encoding') &&
        (!/^\d{1,9}$/.test(declared.trim()) || Number(declared) !== received)) {
        throw new IncompleteResponseBody(received, /^\d{1,9}$/.test(declared.trim()) ? Number(declared) : null,
          text.startsWith('{'), text.endsWith('}'));
      }
      return JSON.parse(text);
    } finally { clearTimeout(timeout); }
  };
}

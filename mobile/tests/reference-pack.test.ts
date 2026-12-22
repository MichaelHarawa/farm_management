import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { test } from 'node:test';
import { invoiceReferenceDetail } from '../src/finance/invoice-references';
import { ReferencePackReader } from '../src/finance/reference-pack-client';
import { isReferencePackPath, packBootstrap, packContinuation } from '../src/finance/reference-paths';
import { ApiError, AuthClient, IncompleteResponseBody, httpTransport } from '../src/auth/client';
import { referenceCheckMessage, runReferenceCheck } from '../src/test/reference-pack-check';
import { boundaryA, boundaryB, boundaryC, nextBoundaryBackend, selectedBoundaryBackend } from '../src/test/backend-policy';
import { canonical } from '../src/db/repository';
import { entity as operationalEntity, pack as operationalPack } from '../src/sync/protocol';
import { referencePackId, referencePackEntity, referencePackManifest, referencePackPage, referencePackDelta,
  parseReferencePackManifest, parseReferencePackDelta, verifyReferencePackPages } from '../src/finance/reference-pack';

const deployment = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', device = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
const actor = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc', epoch = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd';
const entityId = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee', snapshotId = 'ffffffff-ffff-4fff-8fff-ffffffffffff';
const scope = 'a'.repeat(64), hash = async (value: string) => createHash('sha256').update(value).digest('hex');
const expected = { identity: { deploymentId: deployment, deviceId: device, actorId: actor }, epoch, scopeRevision: scope };
const context = { financial_reference_pack_version: 1, pack_id: referencePackId, deployment_id: deployment,
  stream_epoch: epoch, device_id: device, actor_id: actor, scope_revision: scope, server_time: '2026-10-15T15:00:00Z',
  access: 'online_only_current_finance_writer', offline_cache_seconds: 0, financial_uploads: false };
const reference = { reference_id: actor, reference_version: scope, source_type: 'loan', label: 'Synthetic source', currency: 'MWK',
  cash_pool_id: actor, cash_pool_semantics: 'source_specific', balance_semantics: 'not_a_cash_balance_or_reservation' };
const funding = { entity_type: 'finance.funding_selection', entity_uuid: entityId, revision: '9007199254740993',
  payload: { financial_projection_version: 1, reference, available: true, source_version: scope } };
const invoice = { entity_type: 'finance.invoice_reference', entity_uuid: snapshotId, revision: '1',
  payload: { financial_projection_version: 1, invoice: { invoice_group_id: device, invoice_version: scope, supplier: 'Synthetic supplier',
    invoice_reference: 'SYNTHETIC-PACK-001', purchase_date: '2026-01-01', currency: 'MWK', original_total_purchase_cost: '150.00',
    line_count: 2, recorded_at: context.server_time, evidence: 'immutable_original_invoice', balance_semantics: 'original_purchase_not_current_outstanding' } } };

async function fixture(groups: unknown[][] = [[funding], [invoice]]) {
  const rows = groups.flat();
  const shared = { ...context, snapshot_id: snapshotId, watermark: '9007199254740995', expires_at: '2026-10-15T15:15:00Z',
    catalog_version: await hash(canonical({ basis: 'financial-reference-pack-private-v1', scope, rows })) };
  const pages = await Promise.all(groups.map(async (entities, page) => ({ ...shared, entities, page, sha256: await hash(canonical(entities)),
    next_page_cursor: page < groups.length - 1 ? `signed-page-${page + 1}` : null,
    delta_cursor: page === groups.length - 1 ? 'signed-delta' : null })));
  const manifest = { ...shared, row_count: rows.length, manifest: pages.map(page => ({ page: page.page,
    row_count: page.entities.length, sha256: page.sha256 })), next_page_cursor: 'signed-page-0' };
  return { manifest, pages, rows };
}
const fragment = { transaction_id: snapshotId, fragment_index: 0, fragment_final: true };
const upsert = { ...funding, ...fragment, sequence: '9007199254740994', kind: 'upsert' };
const delta = { ...context, run_watermark: '9007199254740995', changes: [upsert], fragments: [fragment], next_cursor: 'signed-next', run_complete: true };

test('complete private reference pack preserves exact original values without cache or posting authority', async () => {
  const data = await fixture(), original = structuredClone(data);
  const verified = await verifyReferencePackPages(data.manifest, data.pages, expected, hash);
  assert.deepEqual(verified.rows, data.rows);
  assert.equal(verified.deltaCursor, 'signed-delta');
  assert.equal(verified.rows[0]?.revision, '9007199254740993');
  assert.deepEqual(data, original);
});

test('empty complete reference scope has a genuine hashed empty page', async () => {
  const data = await fixture([[]]);
  const result = await verifyReferencePackPages(data.manifest, data.pages, expected, hash);
  assert.deepEqual(result.rows, []);
  assert.equal(result.manifest.row_count, 0);
});

test('positive financial references cannot expand operational profiles or accepted pack names', () => {
  assert.equal(referencePackEntity.safeParse(funding).success, true);
  assert.equal(operationalEntity.safeParse(funding).success, false);
  assert.equal(operationalPack.safeParse(referencePackId).success, false);
  assert.equal(referencePackEntity.safeParse({ ...funding, entity_type: 'poultry.batch' }).success, false);
});

test('reference entities refuse private fields fake balances unsupported versions and unsafe revision counters', () => {
  for (const extra of [{ source_pk: '7' }, { owner_id: actor }, { available_balance: '100.00' }, { notes: 'Private' }]) {
    assert.equal(referencePackEntity.safeParse({ ...funding, ...extra }).success, false);
    assert.equal(referencePackEntity.safeParse({ ...funding, payload: { ...funding.payload, ...extra } }).success, false);
  }
  for (const value of [0, 1, '0', '01', '1\n', '1.0', '9223372036854775808']) {
    assert.equal(referencePackEntity.safeParse({ ...funding, revision: value }).success, false);
  }
  assert.equal(referencePackEntity.safeParse({ ...funding, payload: { ...funding.payload, financial_projection_version: 2 } }).success, false);
  assert.equal(referencePackEntity.safeParse({ ...invoice, payload: { ...invoice.payload,
    invoice: { ...invoice.payload.invoice, original_total_purchase_cost: 150 } } }).success, false);
});

test('every envelope binds exact deployment actor device epoch scope and forbids an offline grant', async () => {
  const data = await fixture();
  for (const extra of [{ deployment_id: actor }, { device_id: actor }, { actor_id: device }, { stream_epoch: actor }, { scope_revision: 'b'.repeat(64) }]) {
    assert.throws(() => parseReferencePackManifest({ ...data.manifest, ...extra }, expected));
    assert.throws(() => parseReferencePackDelta({ ...delta, ...extra }, expected));
    await assert.rejects(verifyReferencePackPages(data.manifest, data.pages.map(page => ({ ...page, ...extra })), expected, hash));
  }
  for (const extra of [{ offline_cache_seconds: 86400 }, { financial_uploads: true }, { policy_version: 1 }, { pack_id: 'operational-current-v1' }]) {
    assert.equal(referencePackManifest.safeParse({ ...data.manifest, ...extra }).success, false);
    assert.equal(referencePackDelta.safeParse({ ...delta, ...extra }).success, false);
  }
});

test('manifest refuses incomplete counts repeated pages empty intermediate pages and expired or extended lifetime', async () => {
  const { manifest } = await fixture();
  for (const extra of [{ row_count: 3 }, { manifest: [] }, { manifest: [manifest.manifest[0], manifest.manifest[0]] },
    { expires_at: context.server_time }, { expires_at: '2026-10-15T15:15:01Z' }, { watermark: '1\n' }, { watermark: '9223372036854775808' }]) {
    assert.equal(referencePackManifest.safeParse({ ...manifest, ...extra }).success, false);
  }
  const empty = await fixture([[], [funding]]);
  assert.equal(referencePackManifest.safeParse(empty.manifest).success, false);
});

test('all pages and exact content checksums are required before a delta cursor is usable', async () => {
  const data = await fixture();
  for (const pages of [[], [data.pages[0]], [...data.pages].reverse(), [data.pages[0], data.pages[0]]]) {
    await assert.rejects(verifyReferencePackPages(data.manifest, pages, expected, hash));
  }
  for (const extra of [{ watermark: '1' }, { snapshot_id: actor }, { expires_at: '2026-10-15T15:14:59Z' },
    { catalog_version: 'b'.repeat(64) }, { sha256: 'b'.repeat(64) }, { delta_cursor: 'premature-delta' }]) {
    const pages = data.pages.map((page, index) => index === 0 ? { ...page, ...extra } : page);
    await assert.rejects(verifyReferencePackPages(data.manifest, pages, expected, hash));
  }
  const changed = data.pages.map((page, index) => index === 0 ? { ...page, entities: [{ ...funding, revision: '2' }] } : page);
  await assert.rejects(verifyReferencePackPages(data.manifest, changed, expected, hash));
});

test('page ending and original catalog hash cannot be forged with individually valid pages', async () => {
  const data = await fixture();
  await assert.rejects(verifyReferencePackPages({ ...data.manifest, catalog_version: 'b'.repeat(64) },
    data.pages.map(page => ({ ...page, catalog_version: 'b'.repeat(64) })), expected, hash));
  const final = data.pages.map(page => ({ ...page, delta_cursor: null, next_page_cursor: 'not-final' }));
  await assert.rejects(verifyReferencePackPages(data.manifest, final, expected, hash));
  assert.equal(referencePackPage.safeParse({ ...data.pages[0], next_page_cursor: null, delta_cursor: null }).success, false);
});

test('repeated or reordered UUIDs refuse even when the catalog and all page hashes match', async () => {
  for (const groups of [[[funding], [funding]], [[invoice], [funding]], [[funding], [{ ...invoice, entity_uuid: entityId }]]]) {
    const data = await fixture(groups);
    await assert.rejects(verifyReferencePackPages(data.manifest, data.pages, expected, hash));
  }
});

test('delta uses exact bigint sequence bounds and never accepts earlier visible work', () => {
  assert.deepEqual(parseReferencePackDelta(delta, expected, '9007199254740993'), delta);
  assert.throws(() => parseReferencePackDelta(delta, expected, '9007199254740994'));
  assert.throws(() => parseReferencePackDelta(delta, expected, '9007199254740996'));
  for (const value of [9007199254740994, '01', '1.0', '1\n', '9223372036854775808']) {
    assert.equal(referencePackDelta.safeParse({ ...delta, changes: [{ ...upsert, sequence: value }] }).success, false);
  }
  assert.equal(referencePackDelta.safeParse({ ...delta, run_watermark: '9007199254740993' }).success, false);
});

test('hidden-only final fragments are valid but incomplete runs cannot claim completion', () => {
  assert.equal(referencePackDelta.safeParse({ ...delta, changes: [] }).success, true);
  assert.equal(referencePackDelta.safeParse({ ...delta, changes: [], run_complete: false,
    fragments: [{ ...fragment, fragment_final: false }] }).success, true);
  assert.equal(referencePackDelta.safeParse({ ...delta, fragments: [{ ...fragment, fragment_final: false }] }).success, false);
  assert.equal(referencePackDelta.safeParse({ ...delta, fragments: [] }).success, false);
  assert.equal(referencePackDelta.safeParse({ ...delta, fragments: [fragment, fragment] }).success, false);
});

test('delta fragment membership flags order and tombstone identity are strict', () => {
  for (const changes of [[{ ...upsert, transaction_id: actor }], [{ ...upsert, fragment_index: 1 }],
    [{ ...upsert, fragment_final: false }], [upsert, upsert]]) {
    assert.equal(referencePackDelta.safeParse({ ...delta, changes }).success, false);
  }
  const tombstone = { entity_type: 'finance.funding_selection', entity_uuid: entityId, revision: '2',
    ...fragment, sequence: '9007199254740994', kind: 'tombstone' };
  assert.equal(referencePackDelta.safeParse({ ...delta, changes: [tombstone] }).success, true);
  for (const extra of [{ payload: {} }, { entity_type: 'finance.invoice_reference' }, { revision: '1' }, { kind: 'evict_from_pack' }]) {
    assert.equal(referencePackDelta.safeParse({ ...delta, changes: [{ ...tombstone, ...extra }] }).success, false);
  }
});

test('UTF-8 byte budgets fail explicitly and schema does not silently trim original labels', async () => {
  const data = await fixture();
  assert.equal(referencePackManifest.safeParse({ ...data.manifest, next_page_cursor: 'x'.repeat(4097) }).success, false);
  assert.equal(referencePackEntity.safeParse({ ...funding, payload: { ...funding.payload,
    reference: { ...reference, label: ' Synthetic source ' } } }).success, false);
  const oversized = { ...data.pages[0], entities: Array.from({ length: 51 }, () => funding) };
  assert.equal(referencePackPage.safeParse(oversized).success, false);
});

const binding = {...expected.identity,sessionId:snapshotId};
const owner = {...binding,streamEpoch:epoch};
function readerFor(values: unknown[],options:{stop?:number; foreign?:number; enabled?:boolean}={}) {
  const paths:string[]=[];
  const auth = {async readReferencePack(path:string) {
    paths.push(path);
    if (options.stop === paths.length) throw new Error('interrupted');
    return {binding:options.foreign===paths.length ? {...binding,sessionId:device} : binding,response:values[paths.length-1]};
  }};
  return {paths,reader:new ReferencePackReader(auth,owner,hash,()=>true,options.enabled??true)};
}

test('reference download follows hidden fragment tails, withholds all incomplete results and applies withdrawals',async()=>{
  const {manifest,pages}=await fixture();
  const open = {...fragment,fragment_final:false};
  const watermark='9007199254740997';
  const remove = {kind:'tombstone',sequence:'9007199254740996',entity_type:funding.entity_type,
    entity_uuid:entityId,revision:'9007199254740994',...open};
  const first = {...delta,run_watermark:watermark,changes:[remove],fragments:[open],run_complete:false};
  const tail = {...delta,run_watermark:watermark,changes:[],fragments:[{...fragment,fragment_index:1}],next_cursor:'end'};
  const values = [manifest,...pages,first,tail];
  const {reader,paths}=readerFor(values);
  const result=await reader.download();
  assert.deepEqual(result.rows,[invoice]);
  assert.equal(result.watermark,watermark);
  assert.deepEqual(paths,[packBootstrap,packContinuation('signed-page-0',snapshotId),
    packContinuation('signed-page-1',snapshotId),packContinuation('signed-delta'),packContinuation('signed-next')]);
  for(let i=1;i<=values.length;i++) {
    await assert.rejects(readerFor(values,{stop:i}).reader.download(),/interrupted/);
    await assert.rejects(readerFor(values,{foreign:i}).reader.download(),/session_changed/);
  }
  await assert.rejects(readerFor([...values.slice(0,-1),{...tail,fragments:[]}]).reader.download(),/fragment_gap/);
  await assert.rejects(readerFor([...values.slice(0,-1),{...tail,run_watermark:'9007199254740998'}]).reader.download(),/continuation/);
  await assert.rejects(readerFor([manifest,...pages,{...first,changes:[{...remove,revision:'9007199254740995'}]}]).reader.download(),/revision_gap/);
});

test('reference downloads require explicit enablement and current sessions even during asynchronous verification',async()=>{
  const data=await fixture();
  const values=[data.manifest,...data.pages,{...delta,changes:[],fragments:[]}];
  const disabled=readerFor(values,{enabled:false});
  await assert.rejects(disabled.reader.download(),/access_required/);assert.deepEqual(disabled.paths,[]);
  const {reader,paths}=readerFor(values);
  const result=reader.download();
  const concurrent = reader.download();
  reader.close();
  await Promise.all([assert.rejects(concurrent,/busy/),assert.rejects(result,/access_required/)]);
  assert.equal(paths.length,1);
  assert.deepEqual((await readerFor(values).reader.download()).rows,data.rows);
});

test('dedicated versioned GET and no-store response are mandatory for financial packs',async()=>{
  const token = ['header',Buffer.from(JSON.stringify({token_type:'access',user_id:actor,deployment_id:deployment,
    mobile_device_id:device,mobile_session_id:snapshotId,exp:2000000000})).toString('base64url'),'signature'].join('.');
  const transport=httpTransport('https://synthetic.invalid');
  const auth=new AuthClient(transport,{async read(){return null;},async write(){}},async()=>{});
  auth.setAccess(token);
  const original=globalThis.fetch;
  let calls=0;
  try{
    globalThis.fetch=async (_url,init)=>{
      calls++;
      assert.equal(init?.method,'GET');assert.equal(init?.cache,'no-store');
      assert.equal(new Headers(init?.headers).get('X-Mobile-Finance-Reference-Pack-Version'),'1');
      return new Response('{}',{headers:{'Cache-Control':calls===1?'no-store':'public'}});
    };
    assert.deepEqual(await auth.readReferencePack(packBootstrap,expected.identity),{binding,response:{}});
    await assert.rejects(auth.readReferencePack(packContinuation('.signed:1:abc'),expected.identity),/cache_policy/);
    await assert.rejects(auth.request(packBootstrap),/unavailable/);
    await assert.rejects(auth.readFinancialReference(packBootstrap),/unavailable/);
    await assert.rejects(transport(packBootstrap,{},token,{financialReferencePack:1}),/unavailable/);
    for(const path of [packBootstrap+'?actor=x',packContinuation('a')+'&cursor=x',packContinuation('a')+'%2F',
      packBootstrap+'/../commands',packBootstrap+'\n'])assert.equal(isReferencePackPath(path),false);
    assert.equal(calls,2);
  }finally{globalThis.fetch=original;}
});

test('a body shorter or longer than its declared length is rejected before parsing',async()=>{
  const transport=httpTransport('https://synthetic.invalid');
  const original=globalThis.fetch;
  const body='{"label":"Synthetic · loan"}', bytes=Buffer.byteLength(body);
  const respond=(headers:Record<string,string>,text=body)=>{globalThis.fetch=async()=>new Response(text,{headers:{'Cache-Control':'no-store',...headers}});};
  try{
    respond({'Content-Length':String(bytes)});
    assert.deepEqual(await transport('/me',undefined),{label:'Synthetic · loan'});
    respond({});
    assert.deepEqual(await transport('/me',undefined),{label:'Synthetic · loan'});
    for(const declared of [String(bytes+1),String(bytes-1),'12x','']){
      respond({'Content-Length':declared});
      await assert.rejects(transport('/me',undefined),/^Error: response_body_incomplete$/);
    }
    respond({'Content-Length':'3048'},'{"pa');
    const failure=await transport(packBootstrap,undefined,'access',{financialReferencePack:1}).catch((error:unknown)=>error);
    assert.ok(failure instanceof IncompleteResponseBody);
    assert.deepEqual([failure.message,failure.received,failure.declared,failure.opens,failure.closes],['response_body_incomplete',4,3048,true,false]);
    assert.equal(referenceCheckMessage(failure),'A server response arrived incomplete (response_body_incomplete: received 4 of 3048 '+
      'declared bytes, starts with { and does not end with }). Nothing partial is shown.');
    assert.doesNotMatch(referenceCheckMessage(failure),/"pa/);
    respond({'Content-Length':String(bytes+40),'Content-Encoding':'gzip'});
    assert.deepEqual(await transport('/me',undefined),{label:'Synthetic · loan'});
  }finally{globalThis.fetch=original;}
});

test('payment parent review checks exact amounts, all original lines and funding versions without changing pending work',async()=>{
  const data=await fixture();
  const values=[data.manifest,...data.pages,{...delta,changes:[],fragments:[]}];
  const payment={financial_command_version:2,command:'inventory.supplier_payment.record',operation_id:entityId,
    captured_at:context.server_time,depends_on:[],payload:{currency:'MWK',payee:'Synthetic supplier',payment_method:'cash',
      external_reference:'Receipt 1',payment_date:'2026-01-12',total_payment_amount:'50.00',notes:'',
      invoices:[{invoice_group_id:device,invoice_version:scope,total_payment_amount:'50.00',
        lines:[{invoice_line_index:0,amount:'50.00',funding_allocations:[{funding_source:actor,funding_version:scope,amount:'50.00'}]}]}]}};
  const original=structuredClone(payment);
  const line={invoice_line_index:0,original_item_name:'Stock',original_location_name:'Store',captured_quantity:'1.0000',
    captured_unit:'kg',base_quantity:'1.0000',base_unit:'kg',original_line_cost:'100.00',expiry_date:null};
  const detail={invoice_reference_version:1,deployment_id:deployment,device_id:device,scope_revision:scope,server_time:context.server_time,
    access:'online_only_original_actor_finance_writer',offline_cache_seconds:0,financial_uploads:false,detail_version:scope,
    invoice:invoice.payload.invoice,lines:[line,{...line,invoice_line_index:1,original_line_cost:'50.00'}],
    proof:'original_invoice_sources_and_purchase_journals',label_semantics:'original_purchase_names_and_values',
    payment_authority:'none_revalidate_payables_and_cash_on_posting'};
  const read={async invoiceDetail(id:string,version:string){
    assert.equal(id,device);assert.equal(version,scope);return invoiceReferenceDetail.parse(detail);
  }};
  const checked=await readerFor(values).reader.paymentParents(payment,read);
  assert.deepEqual(checked.details,[detail]);
  const removed=await fixture([[invoice]]);
  await assert.rejects(readerFor([removed.manifest,...removed.pages,values.at(-1)]).reader.paymentParents(payment,read),/funding_parent_changed/);
  assert.deepEqual(payment,original);
  const invalid=structuredClone(payment);
  invalid.payload.invoices[0]!.lines[0]!.funding_allocations[0]!.amount='49.99';
  await assert.rejects(readerFor(values).reader.paymentParents(invalid,read),/funding_total_mismatch/);
  invalid.payload.invoices[0]!.invoice_version='b'.repeat(64);
  await assert.rejects(readerFor(values).reader.paymentParents(invalid,read),/invoice_parent_changed/);
});

function checkClient(values: unknown[], bound = binding) {
  const paths: string[] = [];
  return { paths, client: {
    async currentBinding(identity: typeof expected.identity) { assert.deepEqual(identity, expected.identity); return bound; },
    async readReferencePack(path: string) { paths.push(path); return { binding, response: values[paths.length - 1] }; },
  } };
}

test('boundary reference diagnostic shows only a complete verified download and never a partial one', async () => {
  const data = await fixture();
  const values = [data.manifest, ...data.pages, { ...delta, changes: [], fragments: [] }];
  const complete = checkClient(values);
  const result = await runReferenceCheck(complete.client, expected.identity, epoch, hash, () => true, true);
  assert.equal(result.rowCount, 2);
  assert.equal(result.requests, values.length);
  assert.equal(result.canonicalBytes, Buffer.byteLength(canonical(data.rows)));
  assert.deepEqual(result.rows.map(row => [row.kind, row.id]), [['funding', actor], ['invoice', device]]);
  assert.match(result.rows[0]!.detail, /not a cash balance/);
  assert.match(result.rows[1]!.detail, /original MWK 150\.00 .* not current outstanding/);
  for (let stop = 1; stop <= values.length; stop++) {
    const interrupted = checkClient(values);
    await assert.rejects(runReferenceCheck(interrupted.client, expected.identity, epoch, hash, () => true, true, stop),
      /reference_pack_access_required/);
    assert.equal(interrupted.paths.length, stop);
  }
  const disabled = checkClient(values);
  await assert.rejects(runReferenceCheck(disabled.client, expected.identity, epoch, hash, () => true, false), /access_required/);
  await assert.rejects(runReferenceCheck(disabled.client, expected.identity, epoch, hash, () => false, true), /access_required/);
  assert.deepEqual(disabled.paths, []);
  const foreign = checkClient(values, { ...binding, sessionId: device });
  await assert.rejects(runReferenceCheck(foreign.client, expected.identity, epoch, hash, () => true, true), /session_changed/);
  assert.match(referenceCheckMessage(new ApiError(403, 'permission_denied')), /HTTP 403, permission_denied.*Nothing was downloaded/);
  assert.match(referenceCheckMessage(new Error('reference_pack_access_required')), /Nothing partial is shown/);
  assert.match(referenceCheckMessage(new Error('financial_reference_pack_page_mismatch_retain_replica')),
    /verification \(financial_reference_pack_page_mismatch_retain_replica\)/);
  const schema = referencePackPage.safeParse({ ...data.pages[0], expires_at: 'not a time' });
  assert.equal(schema.success, false);
  assert.match(referenceCheckMessage(schema.error), /verification \(schema [a-z_]+ at expires_at\)/);
  assert.match(referenceCheckMessage(new Error('financial_pack_cache_policy_required')), /verification \(financial_pack_cache_policy_required\)/);
  for (const raw of [new Error('Private response text 12.34'), new TypeError('Network request failed'), 'reference_pack_x',
    new Error('payee_FICTITIOUS'), new Error('a'.repeat(30) + '_' + 'b'.repeat(60))]) {
    const message = referenceCheckMessage(raw);
    assert.match(message, /^Finance reference download did not complete/);
    assert.doesNotMatch(message, /Private|12\.34|Network request|FICTITIOUS|aaaa/);
  }
  assert.match(referenceCheckMessage(new TypeError('Network request failed')), /did not complete \(TypeError\)/);
});

test('current binding reports the token that will be sent and refuses another identity without a request', async () => {
  const token = ['header', Buffer.from(JSON.stringify({ token_type: 'access', user_id: actor, deployment_id: deployment,
    mobile_device_id: device, mobile_session_id: snapshotId, exp: 2000000000 })).toString('base64url'), 'signature'].join('.');
  let calls = 0;
  const auth = new AuthClient(async () => { calls++; return {}; }, { async read() { return null; }, async write() {} }, async () => {});
  auth.setAccess(token);
  assert.deepEqual(await auth.currentBinding(expected.identity), binding);
  await assert.rejects(auth.currentBinding({ ...expected.identity, deviceId: entityId }), /identity_mismatch/);
  assert.equal(calls, 0);
  auth.lock();
  await assert.rejects(auth.currentBinding(expected.identity), /session_locked/);
});

test('boundary backend switching keeps A to B and adds only the 7078 reference server', () => {
  const compiled = { environment: 'development', apiBaseUrl: boundaryA } as Parameters<typeof selectedBoundaryBackend>[1];
  assert.equal(nextBoundaryBackend(boundaryA), boundaryB);
  assert.equal(nextBoundaryBackend(boundaryB), boundaryC);
  assert.equal(nextBoundaryBackend(boundaryC), boundaryA);
  assert.equal(selectedBoundaryBackend(boundaryC, compiled, true).apiBaseUrl, boundaryC);
  assert.throws(() => selectedBoundaryBackend('http://10.0.2.2:7075/api/v1', compiled, true), /unavailable/);
  assert.throws(() => selectedBoundaryBackend(boundaryC, compiled, false), /unavailable/);
  assert.throws(() => selectedBoundaryBackend(boundaryC, { ...compiled, apiBaseUrl: boundaryB }, true), /unavailable/);
  assert.throws(() => nextBoundaryBackend('http://10.0.2.2:7079/api/v1'), /unavailable/);
});

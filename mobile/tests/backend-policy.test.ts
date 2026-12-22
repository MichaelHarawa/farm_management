import test from 'node:test';
import assert from 'node:assert/strict';
import { rollbackClock } from '../src/test/rollback-clock';
import { boundaryA, boundaryB, selectedBoundaryBackend, selectedTestBackend, testBackendA, testBackendB } from '../src/test/backend-policy';
test('synthetic backend switching is explicitly gated to two local acceptance APIs', () => {
  const compiled = { environment: 'development' as const, apiBaseUrl: testBackendA };
  assert.equal(selectedTestBackend(testBackendB, compiled, true).apiBaseUrl, testBackendB);
  for (const base of ['http://10.0.2.2:7070/api/v1', 'https://farm.example/api/v1', testBackendB + '/extra']) {
    assert.throws(() => selectedTestBackend(base, compiled, true));
  }
  assert.throws(() => selectedTestBackend(testBackendB, compiled, false));
  assert.throws(() => selectedTestBackend(testBackendB, { ...compiled, environment: 'production' }, true));
});

test('disposable switches require the dedicated profile and reject retained and foreign hosts', () => {
  const compiled = { environment: 'development' as const, apiBaseUrl: boundaryA };
  for (const api of [boundaryA, boundaryB]) {
    assert.equal(selectedBoundaryBackend(api, compiled, true).apiBaseUrl, api);
    assert.throws(() => selectedBoundaryBackend(api, compiled, false));
    assert.throws(() => selectedBoundaryBackend(api, { ...compiled, environment: 'production' }, true));
    assert.throws(() => selectedTestBackend(api, compiled, true));
  }
  for (const api of [testBackendA, testBackendB, 'http://10.0.2.2:7075/api/v1', boundaryB + '/extra']) {
    assert.throws(() => selectedBoundaryBackend(api, compiled, true));
    assert.throws(() => selectedBoundaryBackend(boundaryA, { ...compiled, apiBaseUrl: api }, true));
  }
});

test('rollback probe affects only the first clock observation of one explicit test read', async () => {
  const clock = rollbackClock(), other = rollbackClock(), start = Date.now();
  await assert.rejects(clock.probe(async () => {
    assert(other.now() >= start);
    assert(clock.now() <= Date.now() - 86_400_000);
    assert(clock.now() >= start);
    throw new Error('financial_storage_clock_rollback');
  }), /financial_storage_clock_rollback/);
  await assert.rejects(clock.probe(async () => { throw new Error('busy'); }), /busy/);
  assert(clock.now() >= start);
  await assert.rejects(clock.probe(async () => []), /financial_rollback_not_refused/);
  assert(clock.now() >= start);
});

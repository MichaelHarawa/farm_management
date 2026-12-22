import type { AppSettings } from '../config';
export const testBackendA = 'http://10.0.2.2:7071/api/v1';
export const testBackendB = 'http://10.0.2.2:7072/api/v1';
export function testBackendAvailable(settings: AppSettings, enabled: boolean): boolean {
  return enabled && settings.environment === 'development' && [testBackendA, testBackendB].includes(settings.apiBaseUrl);
}
export function selectedTestBackend(base: string, compiled: AppSettings, enabled: boolean): AppSettings {
  if (!testBackendAvailable(compiled, enabled) || ![testBackendA, testBackendB].includes(base)) throw new Error('test_backend_unavailable');
  return { ...compiled, apiBaseUrl: base };
}

export const boundaryA = 'http://10.0.2.2:7076/api/v1';
export const boundaryB = 'http://10.0.2.2:7077/api/v1';
/** Prompt 04 online-only reference download server. No evidence fixture, clock probe or upload. */
export const boundaryC = 'http://10.0.2.2:7078/api/v1';
const boundaryOrder = [boundaryA, boundaryB, boundaryC] as const;
export function selectedBoundaryBackend(base: string, compiled: AppSettings, enabled: boolean): AppSettings {
  if (!enabled || compiled.environment !== 'development' || compiled.apiBaseUrl !== boundaryA ||
      !(boundaryOrder as readonly string[]).includes(base)) throw new Error('test_backend_unavailable');
  return { ...compiled, apiBaseUrl: base };
}
/** A -> B -> C -> A. The original A -> B switch used by prompt 03 is unchanged. */
export function nextBoundaryBackend(base: string): string {
  const index = (boundaryOrder as readonly string[]).indexOf(base);
  if (index < 0) throw new Error('test_backend_unavailable');
  return boundaryOrder[(index + 1) % boundaryOrder.length]!;
}

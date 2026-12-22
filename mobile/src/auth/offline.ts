export interface OfflineClock { validatedLocalMs: number; validatedServerMs: number; highWaterMs: number; operationalDays: number; sensitiveHours: number }
export function offlineAccess(clock: OfflineClock, now: number, sensitive = false): { allowed: boolean; cutoff: number; reason?: string } {
  const duration = sensitive ? Math.min(clock.sensitiveHours, 24) * 3600_000 : Math.min(clock.operationalDays, 7) * 86400_000;
  const cutoff = clock.validatedServerMs + duration;
  if (![clock.validatedLocalMs, clock.validatedServerMs, clock.highWaterMs, now, duration].every(Number.isFinite) || duration <= 0) return { allowed: false, cutoff, reason: 'invalid_clock' };
  if (now < clock.highWaterMs - 2000 || now < clock.validatedLocalMs) return { allowed: false, cutoff, reason: 'clock_rollback' };
  // Permitted clock jitter must not move the effective cutoff backwards.
  const estimatedServerMs = clock.validatedServerMs + Math.max(now, clock.highWaterMs) - clock.validatedLocalMs;
  return estimatedServerMs < cutoff ? { allowed: true, cutoff } : { allowed: false, cutoff, reason: 'offline_window_expired' };
}


/** Recheck around every private unlock. Persist a denial before returning an
 * error so correcting the clock cannot silently revive the cached session. */
export async function requireCachedAccess(clock: OfflineClock, now: number, deny: () => Promise<void>) {
  const access = offlineAccess(clock, now);
  if (!access.allowed) {
    await deny();
    throw new Error(access.reason);
  }
  clock.highWaterMs = Math.max(clock.highWaterMs, now);
}

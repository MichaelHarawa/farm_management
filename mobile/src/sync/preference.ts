import type { Repository } from '../db/repository';

export type SyncMode = 'manual' | 'automatic';
const key = 'operational-sync-mode';

// Metadata belongs to the bound account, installation and deployment. It
// survives a scope reset, unlike the downloaded pack and its cursor.
export async function syncMode(repo: Repository): Promise<SyncMode> {
  return await repo.metadata(key) === 'automatic' ? 'automatic' : 'manual';
}

export async function setSyncMode(repo: Repository, mode: SyncMode) {
  if (mode !== 'manual' && mode !== 'automatic') throw new Error('invalid_sync_mode');
  await repo.setMetadata(key, mode);
}

export async function automaticAllowed(repo: Repository) {
  if (await syncMode(repo) !== 'automatic') return false;
  // A diagnostic hold can only restrict an explicit user choice.
  return !await repo.metadata('native-phase4-manual') && !await repo.metadata('native-phase5-manual');
}

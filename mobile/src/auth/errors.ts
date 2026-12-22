import { ApiError } from './client';

const stages = {
  sign_in_request: 'Django sign-in', device_registration: 'device registration',
  encrypted_store: 'encrypted local storage', current_user: 'current-user validation',
  capabilities: 'capability validation', save_session: 'secure session persistence',
  financial_online: 'current online financial authorization', financial_cached: 'cached financial authorization',
} as const;
export type SessionStage = keyof typeof stages;

const needsLogin = 'Sign in online with the original account for this farm. Saved work remains on this device.';
const storageUnavailable = 'The encrypted records could not be opened. Do not reset the app. Contact support to check the device key.';
const sessionMessages = new Map([
  ['sign_in_required', needsLogin],
  ['online_sign_in_required', needsLogin],
  ['original_identity_mismatch', needsLogin],
  ['database_key_missing', storageUnavailable],
  ['invalid_database_key', storageUnavailable],
  ['sqlcipher_native_build_required', 'Open the installed Android app with encrypted storage support.'],
  ['database_upgrade_required', 'Update the app to open these records. Do not clear app storage.'],
  ['mobile_backend_not_ready', 'The farm server is not ready for mobile access. Try again later.'],
  ['device_lock_required', 'Set up a secure Android screen lock before opening saved records.'],
  ['device_unlock_cancelled', 'Device unlock was cancelled. Try again to open your saved records.'],
  ['offline_window_expired', 'Offline access has expired. Sign in online to reopen your saved work.'],
  ['clock_rollback', 'The device clock moved backwards. Check the date and time, then sign in online. Your saved work is retained.'],
  ['financial_storage_reauthentication_required', 'Financial evidence needs fresh online authorization. Original local work is retained.'],
]);

export function sessionErrorMessage(error: unknown, stage?: SessionStage): string {
  // Only application-owned codes/statuses and fixed stage labels. Never display
  // arbitrary native SQL, server bodies, fetch errors, passwords or key material.
  let message = 'Could not open the session. Check the connection, credentials, device unlock and backend readiness. Existing local work is retained.';
  if (error instanceof Error && sessionMessages.has(error.message)) message = sessionMessages.get(error.message)!;
  else if (error instanceof ApiError && [400, 401, 403, 404, 409, 429, 500, 503].includes(error.status)) {
    message = `Backend request failed (HTTP ${error.status}). Check credentials, device access and backend readiness. Existing local work is retained.`;
  }
  return stage ? `${message} Step: ${stages[stage]}.` : message;
}

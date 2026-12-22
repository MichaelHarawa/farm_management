import { ApiError } from './client';

const stages = {
  sign_in_request: 'Django sign-in', device_registration: 'device registration',
  encrypted_store: 'encrypted local storage', current_user: 'current-user validation',
  capabilities: 'capability validation', save_session: 'secure session persistence',
  financial_online: 'current online financial authorization', financial_cached: 'cached financial authorization',
} as const;
export type SessionStage = keyof typeof stages;

export function sessionErrorMessage(error: unknown, stage?: SessionStage): string {
  // Only application-owned codes/statuses and fixed stage labels. Never display
  // arbitrary native SQL, server bodies, fetch errors, passwords or key material.
  const allowed = ['database_key_missing', 'invalid_database_key', 'original_identity_mismatch',
    'sqlcipher_native_build_required', 'database_upgrade_required', 'sign_in_required',
    'mobile_backend_not_ready',
    'online_sign_in_required', 'device_lock_required', 'device_unlock_cancelled'];
  let message = 'Could not open the session. Check the connection, credentials, device unlock and backend readiness. Existing local work is retained.';
  if (error instanceof Error && error.message === 'offline_window_expired') {
    message = 'Offline access has expired. Sign in online to reopen your saved work.';
  } else if (error instanceof Error && error.message === 'clock_rollback') {
    message = 'The device clock moved backwards. Check the date and time, then sign in online. Your saved work is retained.';
  } else if (error instanceof Error && error.message === 'financial_storage_reauthentication_required') {
    message = 'Financial evidence needs fresh online authorization. Original local work is retained.';
  } else if (error instanceof Error && allowed.includes(error.message)) message = error.message;
  else if (error instanceof ApiError && [400, 401, 403, 404, 409, 429, 500, 503].includes(error.status)) {
    message = `Backend request failed (HTTP ${error.status}). Check credentials, device access and backend readiness. Existing local work is retained.`;
  }
  return stage ? `${message} Step: ${stages[stage]}.` : message;
}

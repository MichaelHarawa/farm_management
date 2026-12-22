import { useEffect, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { Redirect } from 'expo-router';
import { useSession } from '../src/auth/session';
import { phase6Boundary } from '../src/build-mode.native';
import { Body, Button, Card, ErrorMessage, Notice, Screen } from '../src/components/ui';
import { sha256 } from '../src/db/native';
import { boundaryC } from '../src/test/backend-policy';
import { referenceCheckMessage, runReferenceCheck, type ReferenceCheckResult } from '../src/test/reference-pack-check';

/** Prompt 04 boundary diagnostic. Online only; nothing is stored, queued, posted or uploaded. */
export default function FinanceReferenceCheck() {
  const { session, settings, busy, sessionOwnerCurrent } = useSession();
  const enabled = phase6Boundary && settings.apiBaseUrl === boundaryC;
  const [result, setResult] = useState<{ owner: object; value: ReferenceCheckResult } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [running, setRunning] = useState(false);
  const active = useRef(false), mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  // Zero offline cache seconds: drop the view whenever the app leaves the foreground.
  useEffect(() => {
    const subscription = AppState.addEventListener('change', value => { if (value !== 'active') setResult(null); });
    return () => subscription.remove();
  }, []);
  // A result is rendered only for the exact session object that downloaded it.
  const visible = result && session && result.owner === session ? result.value : null;

  async function run(interrupt: boolean) {
    if (!session || active.current || busy) return;
    const owner = session;
    active.current = true; setRunning(true); setError(null); setResult(null); setAttempt(value => value + 1);
    try {
      const value = await runReferenceCheck(owner.client, owner.pointer.identity, owner.capabilities.stream_epoch, sha256,
        () => mounted.current && sessionOwnerCurrent(owner), enabled, interrupt ? 2 : undefined);
      if (mounted.current && sessionOwnerCurrent(owner)) setResult({ owner, value });
    } catch (failure) {
      if (mounted.current) setError(referenceCheckMessage(failure));
    } finally {
      active.current = false;
      if (mounted.current) setRunning(false);
    }
  }
  if (!enabled || !session) return <Redirect href="/" />;
  return <Screen title="Finance reference download">
    <Card title="Prompt 04 • online-only finance references">
      <Body>Disposable synthetic server only. Downloads the funding sources and original invoices this account may select for a supplier payment. The server allows zero offline cache time: nothing is saved on the phone, and the view clears when the app leaves the foreground.</Body>
      <Body>Account: {session.user.username}. Roles: {session.user.roles.map(role => role.name).join(', ')}.</Body>
      <Body>Original invoice totals are not what is owed today, and funding sources are not cash balances. No payment can be made here.</Body>
      <Button disabled={busy || running} title="Download finance references (online only)" onPress={() => { void run(false); }} />
      <Button disabled={busy || running} title="Test: interrupt download after first page" onPress={() => { void run(true); }} />
      <Button disabled={running || !visible} title="Clear downloaded view" onPress={() => setResult(null)} />
      <ErrorMessage message={error} announcementKey={attempt} />
    </Card>
    {visible && <Card title="Verified complete download • online view only">
      <Notice message={`${visible.rowCount} references from a complete snapshot and finished change run. ${visible.requests} requests, ${visible.canonicalBytes} bytes of verified rows.`} />
      <Body>Server time: {visible.serverTime}. Watermark: {visible.watermark}. Scope: {visible.scopeRevision.slice(0, 12)}…</Body>
      {visible.rows.map(row => <Card key={row.id} title={row.kind === 'funding' ? 'Funding source' : 'Original invoice'}>
        <Body>{row.title}</Body>
        <Body>{row.detail}</Body>
        <Body>Reference {row.id} • version {row.version}…</Body>
      </Card>)}
    </Card>}
  </Screen>;
}

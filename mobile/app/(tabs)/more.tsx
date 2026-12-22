import { router } from 'expo-router';
import { useSession } from '../../src/auth/session';
import { Body, Button, Card, Screen } from '../../src/components/ui';
import { NativeAccountCheck } from '../../src/components/native-account-check';
import { NativePoultryCheck } from '../../src/components/native-poultry-check';
import { developmentChecksEnabled,phase4Pilot,phase6Evidence,phase6Boundary } from '../../src/build-mode.native';
import { boundaryC } from '../../src/test/backend-policy';
export default function More() {
  const { session, busy, lock, signOut, settings, testControls, switchTestBackend, testRefresh } = useSession();
  return <Screen title="More"><Card title="Account & deployment"><Body>{session?.user.username} • {settings.environment}</Body>
    <Body>{settings.apiBaseUrl}</Body><Body>Roles: {session?.user.roles.map((role) => role.name).join(', ')}</Body><Body>Capabilities are cached evidence, not permission to bypass server rules.</Body></Card>
    {phase6Boundary && session && <Body>Disposable deployment {session.pointer.identity.deploymentId}</Body>}
    <Button disabled={busy} title="Lock local session" onPress={() => { void lock(); }} />
    <Button disabled={busy} title="Sign out / switch account" onPress={() => { void signOut(); }} />
    {phase4Pilot&&<Button disabled={busy} title="Phase4 native acceptance checks" onPress={()=>router.push('/native-sync-check')}/>}
    <NativePoultryCheck />
    {(phase6Evidence || (phase6Boundary && settings.apiBaseUrl !== boundaryC)) && <Button disabled={busy} title="Phase6 financial evidence access checks" onPress={() => router.push('/financial-evidence-check')} />}
    {phase6Boundary && session && settings.apiBaseUrl === boundaryC && <Button disabled={busy} title="Finance reference download checks" onPress={() => router.push('/finance-reference-check')} />}
    {developmentChecksEnabled && <NativeAccountCheck />}
    {testControls && <Card title="Synthetic backend acceptance controls">
      <Body>Only the owned test APIs on ports {phase6Boundary ? '7076/7077/7078' : '7071/7072'}. Switching locks the current session and requires online sign-in; original encrypted work is retained. Refresh calls Django and may require reauthentication.</Body>
      <Button disabled={busy} title="Switch synthetic test backend" onPress={() => { void switchTestBackend(); }} />
      <Button disabled={busy} title="Test real token refresh" onPress={() => { void testRefresh(); }} />
    </Card>}
    <Body>Sign-out retains encrypted drafts for their original user. Phone loss, uninstall or an invalidated encryption key can make never-uploaded work unrecoverable. Android backup is excluded. Sensitive finance/payroll access is not delivered.</Body>
    {developmentChecksEnabled && <Card title="Development-only native storage check"><Body>Lock this session first, then test a separate synthetic database. Android PIN dialogs must not keep a user’s farm session unlocked in the background.</Body>
      <Button disabled={busy} title="Lock session & open native storage checks" onPress={() => {
        void lock().then(() => router.push('/native-storage-check')).catch(() => {});
      }} /></Card>}
  </Screen>;
}

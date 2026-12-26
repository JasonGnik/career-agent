import { useEffect, useState, type FormEvent } from 'react';
import { ArrowUpRight, ContactRound } from 'lucide-react';
import { api } from '../api';

type LookupPreferences = {
  available: boolean;
  shared_background: boolean;
  verify_work_email: boolean;
  search_limit: number;
  searches_used: number;
};

type Connection = {
  connected: boolean;
  managed: boolean;
  can_sign_in: boolean;
  workspaces: { id: string; name: string }[];
};

const endpoint = '/settings/monid';
const preferencesPath = '/recruiters/preferences';

export function Monid() {
  const [connection, setConnection] = useState<Connection>();
  const [preferences, setPreferences] = useState<LookupPreferences>();
  const [workspace, setWorkspace] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    api<Connection>(endpoint, { signal: controller.signal })
      .then(setConnection)
      .catch(() => { if (!controller.signal.aborted) setError('Could not read the Monid connection. Reload to try again.'); });
    api<LookupPreferences>(preferencesPath, { signal: controller.signal })
      .then(setPreferences)
      .catch(() => { if (!controller.signal.aborted) setError('Could not read recruiter settings. Reload to try again.'); });
    const url = new URL(window.location.href);
    if (url.searchParams.get('monid') === 'failed') setError('Monid sign-in did not finish. Try again.');
    if (url.searchParams.has('monid')) {
      url.searchParams.delete('monid');
      window.history.replaceState(null, '', url);
    }
    return () => controller.abort();
  }, []);

  async function act(action: () => Promise<void>) {
    setBusy(true);
    setError('');
    try {
      await action();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not connect to Monid.');
    } finally {
      setBusy(false);
    }
  }

  function savePreferences(changes: Partial<Pick<LookupPreferences, 'shared_background' | 'verify_work_email'>>) {
    if (!preferences) return;
    setPreferences({ ...preferences, ...changes });
    void act(async () => {
      try {
        const { shared_background, verify_work_email } = { ...preferences, ...changes };
        setPreferences(await api<LookupPreferences>(preferencesPath, {
          method: 'PUT', body: JSON.stringify({ enabled: false, shared_background, verify_work_email }),
        }));
      } catch (cause) {
        setPreferences(preferences);
        throw cause;
      }
    });
  }

  function connectCode(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const code = new FormData(form).get('code');
    void act(async () => {
      setConnection(await api<Connection>(endpoint + '/code', { method: 'POST', body: JSON.stringify({ code }) }));
      form.reset();
    });
  }

  return <section id="monid" className="settings-panel" aria-labelledby="monid-title">
    <header className="connection-heading">
      <h2 id="monid-title"><ContactRound size={22} aria-hidden /> Monid</h2>
      {connection && <strong className={connection.connected ? 'connected' : ''} aria-live="polite">
        {connection.connected ? 'Connected' : 'Not connected'}
      </strong>}
    </header>
    <p>Turn on <strong>Find recruiter</strong> for a job in Review or Tracker to share the company and job title with Monid. No one is contacted.</p>
    {connection?.managed && <p>Your installation manages this connection.</p>}
    {connection && !connection.managed && <>
      {!!connection.workspaces.length && <form className="settings-fields" onSubmit={event => {
        event.preventDefault();
        void act(async () => setConnection(await api<Connection>(endpoint + '/workspace', {
          method: 'POST', body: JSON.stringify({ workspace_id: workspace }),
        })));
      }}>
        <label>Monid workspace
          <select required value={workspace} onChange={event => setWorkspace(event.target.value)}>
            <option value="">Choose a workspace</option>
            {connection.workspaces.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </label>
        <div className="settings-actions"><button type="submit" disabled={busy}>Connect workspace</button></div>
      </form>}
      {!connection.workspaces.length && (connection.connected || connection.can_sign_in) && <div className="settings-actions">
        {connection.can_sign_in && !connection.connected && <button type="button" disabled={busy} onClick={() => void act(async () => {
          const { url } = await api<{ url: string }>(endpoint + '/authorize', { method: 'POST' });
          window.location.assign(url);
        })}>Sign in with Monid</button>}
        {connection.connected && <button type="button" disabled={busy} onClick={() => void act(async () => {
          setConnection(await api<Connection>(endpoint, { method: 'DELETE' }));
        })}>Disconnect</button>}
      </div>}
      {!connection.workspaces.length && !connection.connected && <details open={!connection.can_sign_in}>
        <summary>Connect with a code</summary>
        <form className="settings-fields" onSubmit={connectCode}>
          <a href="https://app.monid.ai/access/api-keys" target="_blank" rel="noopener noreferrer">Open Monid <ArrowUpRight size={16} aria-hidden /></a>
          <p>In Monid, choose Create API key and copy the code it shows. Paste it here to connect.</p>
          <label>Connection code
            <input name="code" type="password" required autoComplete="new-password" spellCheck={false} />
          </label>
          <div className="settings-actions"><button type="submit" disabled={busy}>{busy ? 'Connecting…' : 'Connect Monid'}</button></div>
        </form>
      </details>}
    </>}
    {preferences?.available && <fieldset className="settings-fields" disabled={busy}>
      <p>{preferences.searches_used} of {preferences.search_limit} free searches used today. Profile and email checks each have a separate daily limit of 30 free calls.</p>
      <label><input type="checkbox" checked={preferences.verify_work_email} disabled={!connection?.connected}
        onChange={event => savePreferences({ verify_work_email: event.target.checked })} /> Show verified work email</label>
      <p>Monid can return a work email when checking an employer. Career Agent saves it only if you turn this on.</p>
      <label><input type="checkbox" checked={preferences.shared_background} disabled={!connection?.connected}
        onChange={event => savePreferences({ shared_background: event.target.checked })} /> Show people with shared background</label>
      {preferences.shared_background && <p>Monid can look for people at the company who share your school or a past employer.</p>}
    </fieldset>}
    {error && <p role="alert">{error}</p>}
  </section>;
}

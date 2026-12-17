import { useEffect, useState, type FormEvent } from 'react';
import { ArrowUpRight, ContactRound } from 'lucide-react';
import { api } from '../api';

type Connection = {
  connected: boolean;
  managed: boolean;
  can_sign_in: boolean;
  workspaces: { id: string; name: string }[];
};

const endpoint = '/settings/monid';
const preferencesPath = '/recruiters/preferences';

type LookupPreferences = {
  enabled: boolean;
  shared_background: boolean;
  job_limit: number;
  available: boolean;
};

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

  function savePreferences(changes: Partial<Pick<LookupPreferences, 'enabled' | 'shared_background'>>) {
    if (!preferences) return;
    const { enabled, shared_background } = preferences;
    setPreferences({ ...preferences, ...changes });
    void act(async () => {
      try {
        setPreferences(await api<LookupPreferences>(preferencesPath, {
          method: 'PUT', body: JSON.stringify({ enabled, shared_background, ...changes }),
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
    <h2 id="monid-title"><ContactRound size={22} aria-hidden /> Monid</h2>
    <p>Monid finds recruiters and hiring managers, their LinkedIn profiles, and work emails it can verify. Career Agent uses Monid’s free tools only.</p>
    {connection && <strong className={connection.connected ? 'connected' : ''} aria-live="polite">
      {connection.connected ? 'Monid connected' : 'Monid disconnected'}
    </strong>}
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
      {!connection.workspaces.length && <div className="settings-actions">
        {connection.can_sign_in && <button type="button" disabled={busy} onClick={() => void act(async () => {
          const { url } = await api<{ url: string }>(endpoint + '/authorize', { method: 'POST' });
          window.location.assign(url);
        })}>{connection.connected ? 'Reconnect Monid' : 'Sign in with Monid'}</button>}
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
      <label><input type="checkbox" role="switch" checked={preferences.enabled}
        disabled={!connection?.connected && !preferences.enabled}
        onChange={event => savePreferences({ enabled: event.target.checked })} /> Find recruiters for jobs I say Yes to</label>
      <p>Up to {preferences.job_limit} jobs a day, using free lookups. The daily limits reset at midnight UTC.</p>
      <label><input type="checkbox" checked={preferences.shared_background} disabled={!preferences.enabled || !connection?.connected}
        onChange={event => savePreferences({ shared_background: event.target.checked })} /> Show people with shared background</label>
      {preferences.shared_background && <p>Monid can look for people at the company who share your school or a past employer.</p>}
    </fieldset>}
    {error && <p role="alert">{error}</p>}
  </section>;
}

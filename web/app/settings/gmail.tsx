import { useState } from 'react';
import { ArrowUpRight, Mail } from 'lucide-react';
import { api } from '../api';
import type { Settings } from './provider';

export function Gmail({ settings }: { settings: Settings }) {
  const [active, setActive] = useState(settings.gmail_provider ?? 'direct');
  const [provider, setProvider] = useState(active);
  const [connected, setConnected] = useState(settings.gmail_connected);
  const [url, setUrl] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const composio = provider === 'composio';
  const configured = composio ? settings.composio_configured : settings.gmail_configured;

  async function connect(action: 'connect' | 'check') {
    setBusy(true);
    setError('');
    try {
      const path = '/settings/gmail/' + action + (composio ? '?provider=composio' : '');
      if (action === 'connect') {
        const result = await api<{ url: string }>(path, { method: 'POST' });
        setUrl(result.url);
      } else {
        await api(path, { method: 'POST' });
        setActive(provider);
        setConnected(true);
        setUrl('');
      }
    } catch (err) {
      if (action === 'check' && provider === active) setConnected(false);
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section id="gmail" className="settings-panel" aria-labelledby="gmail-title">
      <h2 id="gmail-title"><Mail size={22} aria-hidden /> Gmail</h2>
      <strong aria-live="polite" className={connected ? 'connected' : ''}>
        {connected ? 'Connected' : 'Not connected'}
      </strong>
      <p>Read-only access lets Career Agent find verification codes and track employer replies.</p>
      <fieldset className="provider" disabled={busy}>
        <legend>Gmail provider</legend>
        {(['direct', 'composio'] as const).map(value => <label key={value}>
          <input type="radio" name="gmail_provider" value={value} checked={provider === value}
            onChange={() => {setProvider(value); setUrl(''); setError('');}} />
          {value === 'direct' ? 'Direct OAuth' : 'Composio'}
        </label>)}
      </fieldset>
      {connected && provider !== active && <p>{active === 'direct' ? 'Direct OAuth' : 'Composio'} stays active until the new connection passes its check.</p>}
      {composio ? <>
        <p>Messages and codes pass through Composio. Use a Gmail config with only <code>gmail.readonly</code>.</p>
        {!configured && <p>Set <code>COMPOSIO_API_KEY</code>, <code>COMPOSIO_GMAIL_AUTH_CONFIG_ID</code> and <code>COMPOSIO_USER_ID</code> on the server.</p>}
      </> : !configured && <p>To connect, save your Google Desktop OAuth client as <code>google/client_secret.json</code> in your data folder.</p>}
      {url && <p><a href={url} target="_blank" rel="noopener noreferrer">Continue to {composio ? 'Composio' : 'Google'} <ArrowUpRight size={16} aria-hidden /></a> within five minutes, then check the connection here.</p>}
      <div className="settings-actions">
        <button disabled={!configured || busy} onClick={() => connect('connect')}>{connected && active === provider ? 'Reconnect' : 'Connect Gmail'}</button>
        <button disabled={busy || (composio && !configured)} onClick={() => connect('check')}>Check connection</button>
      </div>
      {error && <p role="alert">{error}</p>}
    </section>
  );
}

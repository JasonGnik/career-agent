'use client';

import Link from 'next/link';
import { useEffect, useState, type FormEvent } from 'react';
import { ArrowUpRight, Mail } from 'lucide-react';
import { api } from '../api';
import { TopBar } from '../shell';
import './settings.css';

type Settings = {
  model_provider: 'anthropic' | 'codex' | null;
  anthropic_key_set: boolean;
  tavily_key_set: boolean;
  run_cap_usd: number | null;
  total_cap_usd: number | null;
  input_rate: number | null;
  output_rate: number | null;
  locked: string[];
  read_only: boolean;
  live_enabled: boolean;
  gmail_connected: boolean;
  gmail_configured: boolean;
};

function Gmail({ settings }: { settings: Settings }) {
  const [connected, setConnected] = useState(settings.gmail_connected);
  const [url, setUrl] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function connect(action: 'connect' | 'check') {
    setBusy(true);
    setError('');
    try {
      if (action === 'connect') {
        const result = await api<{ url: string }>('/settings/gmail/connect', { method: 'POST' });
        setUrl(result.url);
      } else {
        await api('/settings/gmail/check', { method: 'POST' });
        setConnected(true);
        setUrl('');
      }
    } catch (err) {
      if (action === 'check') setConnected(false);
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="settings-panel" aria-labelledby="gmail-title">
      <h2 id="gmail-title"><Mail size={22} aria-hidden /> Gmail</h2>
      <strong role="status" className={connected ? 'connected' : ''}>{connected ? 'Connected' : 'Not connected'}</strong>
      <p>Read-only access lets Career Agent find verification codes for your applications.</p>
      {!settings.gmail_configured && <p>To connect, save your Google Desktop OAuth client as <code>google/client_secret.json</code> in your data folder.</p>}
      {url && <p><a href={url} target="_blank" rel="noopener noreferrer">Continue to Google <ArrowUpRight size={16} aria-hidden /></a> within five minutes, then check the connection here.</p>}
      <div className="settings-actions">
        <button disabled={!settings.gmail_configured || busy} onClick={() => connect('connect')}>{connected ? 'Reconnect' : 'Connect Gmail'}</button>
        <button disabled={busy} onClick={() => connect('check')}>Check connection</button>
      </div>
      {error && <p role="alert">{error}</p>}
    </section>
  );
}

export default function SettingsPage() {
  const [settings, setSettings] = useState<Settings>();
  const [provider, setProvider] = useState('');
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    api<Settings>('/settings').then(result => {
      setSettings(result);
      setProvider(result.model_provider ?? '');
    }).catch(err => setError(err.message));
  }, []);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const changes: Record<string, string | number> = {};
    for (const [key, value] of new FormData(form)) {
      if (typeof value !== 'string' || !value.trim()) continue;
      changes[key] = key.endsWith('_usd') || key.endsWith('_rate') ? Number(value) : value.trim();
    }
    setSaving(true);
    setSaved(false);
    setError('');
    try {
      setSettings(await api<Settings>('/settings', { method: 'PATCH', body: JSON.stringify(changes) }));
      setSaved(true);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      form.querySelectorAll<HTMLInputElement>('input[type=password]').forEach(input => { input.value = ''; });
      setSaving(false);
    }
  }

  const locked = (field: string) => settings?.locked.includes(field);
  function dollars(name: 'run_cap_usd' | 'total_cap_usd' | 'input_rate' | 'output_rate', label: string) {
    const value = settings?.[name];
    return <label>{label} (USD)
      <input type="number" name={name} step="any" min="0.000001" disabled={locked(name)}
        required={value != null} defaultValue={value ?? ''} placeholder="Not set" />
    </label>;
  }

  return (
    <>
      <TopBar context={<Link href="/">Workspace</Link>} />
      <main className="settings-page">
        <h1>Settings</h1>
        {!settings && <p role={error ? 'alert' : 'status'}>{error || 'Loading settings…'}</p>}
        {settings && <div className="settings-columns">
          <form onSubmit={save} onChange={() => setSaved(false)} className="settings-panel">
            <h2>Model and search</h2>
            {settings.locked.length > 0 && <p>Disabled fields are managed by your environment.</p>}
            <fieldset className="provider" disabled={locked('model_provider')}>
              <legend>Model provider</legend>
              {['anthropic', 'codex'].map(value => (
                <label key={value}>
                  <input type="radio" name="model_provider" required value={value}
                    checked={provider === value} onChange={() => setProvider(value)} />
                  {value === 'anthropic' ? 'Anthropic' : 'Codex CLI'}
                </label>
              ))}
            </fieldset>
            {!provider && <p>Unsupported provider</p>}
            {provider === 'codex' && <p>Install Codex CLI and sign in with <code>codex login --device-auth</code>.</p>}
            <div className="settings-pair">
              <label>Anthropic API key
                <input name="anthropic_api_key" type="password" autoComplete="new-password" disabled={locked('anthropic_api_key')} placeholder={settings.anthropic_key_set ? 'Set' : 'Not set'} />
              </label>
              <label>Tavily API key
                <input name="tavily_api_key" type="password" autoComplete="new-password" disabled={locked('tavily_api_key')} placeholder={settings.tavily_key_set ? 'Set' : 'Not set'} />
              </label>
            </div>
            <p>Saved keys stay on this device. Leave a key blank to keep it.</p>
            <h2>Spending limits</h2>
            <div className="settings-pair">
              {dollars('run_cap_usd', 'Per run')}
              {dollars('total_cap_usd', 'Total')}
            </div>
            {provider === 'anthropic' && <details>
              <summary>Anthropic rates per million tokens</summary>
              <div className="settings-pair">
                {dollars('input_rate', 'Input')}
                {dollars('output_rate', 'Output')}
              </div>
            </details>}
            {!settings.live_enabled && <p>Live calls are paused. Saving settings keeps them paused.</p>}
            <div className="settings-actions">
              <button type="submit" disabled={saving || settings.read_only}>{saving ? 'Saving…' : 'Save settings'}</button>
              {saved && <strong role="status">Settings saved</strong>}
              {error && <p role="alert">{error}</p>}
            </div>
          </form>
          <aside>
            <Gmail settings={settings} />
            <Link href="/interview#automation">Daily apply cap and automation <ArrowUpRight size={17} aria-hidden /></Link>
          </aside>
        </div>}
      </main>
    </>
  );
}

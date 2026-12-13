'use client';

import Link from 'next/link';
import { useState } from 'react';
import { ArrowUpRight, Mail } from 'lucide-react';
import { api } from '../api';
import { CommandBar } from '../shell';
import { ProviderForm, useSettings, type Settings } from './provider';
import './settings.css';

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
  const { settings, setSettings, error } = useSettings();

  return (
    <>
      <CommandBar current="Settings">
        {settings && <strong className="settings-submit" data-live={settings.submit_enabled}>
          {settings.submit_enabled ? 'Live · Submission enabled' : 'Dry-run · Submission disabled'}
        </strong>}
      </CommandBar>
      <main className="settings-page">
        <h1>Settings</h1>
        {!settings && <p role={error ? 'alert' : 'status'}>{error || 'Loading settings…'}</p>}
        {settings && <div className="settings-columns">
          <ProviderForm settings={settings} onSettings={setSettings} />
          <aside>
            <Gmail settings={settings} />
            <Link href="/interview#automation">Daily apply cap and automation <ArrowUpRight size={17} aria-hidden /></Link>
          </aside>
        </div>}
      </main>
    </>
  );
}

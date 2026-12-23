import { type ChangeEvent, useEffect, useState } from 'react';
import { ArrowUpRight, Mail } from 'lucide-react';
import { api } from '../api';
import type { Settings } from './provider';

type GmailProvider = 'direct' | 'composio';
type Consent = { url: string; attempt: string };

export function Gmail({ settings }: { settings: Settings }) {
  const [active, setActive] = useState<GmailProvider>(settings.gmail_provider ?? 'direct');
  const [provider, setProvider] = useState<GmailProvider>(
    settings.gmail_connected ? active : !settings.gmail_configured && settings.composio_configured ? 'composio' : 'direct',
  );
  const [connected, setConnected] = useState(settings.gmail_connected);
  const [replacing, setReplacing] = useState(false);
  const [imported, setImported] = useState(false);
  const [consent, setConsent] = useState<Consent>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const composio = provider === 'composio';
  const configured = composio ? settings.composio_configured : settings.gmail_configured || imported;
  const service = composio ? 'Composio' : 'Google';

  useEffect(() => {
    if (!consent) return;
    const { attempt } = consent;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function check() {
      try {
        const { status } = await api<{ status: 'waiting' | 'connected' | 'failed' }>(
          '/settings/gmail/connection/' + encodeURIComponent(attempt) + '?wait=true', { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        if (status === 'waiting') {
          timer = setTimeout(check, 180);
          return;
        }
        if (status === 'connected') {
          setActive(provider);
          setConnected(true);
          setReplacing(false);
        } else {
          setError('Gmail sign-in ended. Try connecting again.');
        }
        setConsent(undefined);
      } catch {
        if (!controller.signal.aborted) {
          setConsent(undefined);
          setError('Could not check Gmail. Reload this page to update its status.');
        }
      }
    }
    void check();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [consent, provider]);

  async function start() {
    const desktop = process.env.NEXT_PUBLIC_CAREER_DESKTOP === '1';
    const popup = desktop ? null : window.open('about:blank', '_blank', 'popup,width=520,height=680');
    if (popup) popup.opener = null;
    setBusy(true);
    setError('');
    try {
      const path = '/settings/gmail/connect' + (composio ? '?provider=composio' : '');
      const result = await api<Consent>(path, { method: 'POST' });
      if (desktop) window.open(result.url, '_blank', 'noopener,noreferrer');
      else if (popup && !popup.closed) popup.location.replace(result.url);
      setConsent(result);
    } catch (err) {
      popup?.close();
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function importClient(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = '';
    if (!file) return;
    setBusy(true);
    setError('');
    try {
      const body = new FormData();
      body.set('file', file);
      await api('/settings/gmail/client', { method: 'POST', body });
      setImported(true);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section id="gmail" className="settings-panel" aria-labelledby="gmail-title">
      <header className="connection-heading">
        <h2 id="gmail-title"><Mail size={22} aria-hidden /> Gmail</h2>
        <strong aria-live="polite" className={connected ? 'connected' : ''}>
          {connected ? 'Connected' : 'Not connected'}
        </strong>
      </header>
      <p>Career Agent reads Gmail for verification codes, application updates and accepted LinkedIn invitations.</p>
      {composio
        ? <p>Messages and codes pass through Composio. Gmail access is read-only.</p>
        : <p>Messages are processed on this computer. Google grants read access to your mailbox.</p>}
      {connected && !consent && <div className="settings-actions">
        <button type="button" disabled={busy} aria-expanded={replacing} onClick={() => {
          setReplacing(!replacing);
          setProvider(active);
          setError('');
        }}>{replacing ? 'Cancel' : 'Replace Gmail account'}</button>
      </div>}
      {(!connected || replacing) && <>
        {configured && !consent && <div className="settings-actions">
          <button className="gmail-connect" type="button" disabled={busy} onClick={start}>
            {busy ? 'Opening sign-in…' : 'Connect Gmail'}
          </button>
        </div>}
        {consent && <div>
          <p role="status">Finish signing in with {service}. Gmail will connect here automatically.</p>
          <a href={consent.url} target="_blank" rel="noopener noreferrer">
            Open {service} sign-in <ArrowUpRight size={16} aria-hidden />
          </a>
        </div>}
        {!configured && (composio
          ? <p>Ask your workspace administrator to set up Composio.</p>
          : <div>
            <label>
              Choose your Google setup file
              <input type="file" accept=".json,application/json" onChange={importClient} disabled={busy} />
            </label>
            <p><a href="https://github.com/JasonGnik/career-agent/blob/main/docs/gmail.md"
              target="_blank" rel="noopener noreferrer">Gmail setup guide <ArrowUpRight size={16} aria-hidden /></a></p>
          </div>)}
        {(settings.composio_configured || active === 'composio') && <details open={composio || undefined}>
          <summary>Connection options</summary>
          <fieldset className="provider" disabled={busy || !!consent}>
            <legend>Gmail provider</legend>
            {(['direct', 'composio'] as const).map(value => <label key={value}>
              <input type="radio" name="gmail_provider" value={value} checked={provider === value}
                onChange={() => { setProvider(value); setError(''); }} />
              {value === 'direct' ? 'Direct OAuth' : 'Composio'}
            </label>)}
          </fieldset>
        </details>}
        {connected && <p>{active === 'direct' ? 'Direct OAuth' : 'Composio'} stays active until the new connection passes its check.</p>}
      </>}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}

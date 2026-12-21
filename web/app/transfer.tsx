'use client';

import { createContext, useContext, useState } from 'react';
import { api } from './api';

export const hosted = process.env.NEXT_PUBLIC_CAREER_HOSTED === '1';
export const desktop = process.env.NEXT_PUBLIC_CAREER_DESKTOP === '1';
export type Account = {
  name: string;
  binding: string;
  needs_profile?: boolean;
  local_accounts?: string[];
  checkpoint_pending?: boolean;
};

type Session = { account: Account; activate: (account: Account) => void };
export const Active = createContext<Session | null>(null);

export function ImportAccount({ account, activate }: Session) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function open(form?: FormData) {
    setBusy(true);
    setError('');
    try {
      const path = form ? '/account/migrate' : '/account/start';
      activate(await api<Account>(path, {
        method: 'POST', body: form && JSON.stringify(Object.fromEntries(form)),
      }));
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not open your profile. Try again.');
    } finally {
      setBusy(false);
    }
  }

  return <form className="account-form" onSubmit={event => {
    event.preventDefault();
    void open(new FormData(event.currentTarget));
  }}>
    <h1>Bring your profile</h1>
    <p>Copy a local account to {account.name}. Your original stays intact. Keys stay on this computer.</p>
    <label>Local account<select name="name" required disabled={busy}>
      {account.local_accounts?.map(name => <option key={name}>{name}</option>)}
    </select></label>
    <label>Local password<input type="password" name="password" required autoComplete="off" /></label>
    {error && <p role="alert">{error}</p>}
    <button className="primary-button" disabled={busy}>{busy ? 'Opening profile…' : 'Copy account'}</button>
    <button type="button" disabled={busy} onClick={() => open()}>Start fresh</button>
  </form>;
}

export function Transfer() {
  const [busy, setBusy] = useState(false);
  const session = useContext(Active);
  const [message, setMessage] = useState('');
  if (!session || (!hosted && !desktop)) return null;
  const { activate, account: { needs_profile: setup } } = session;

  async function run(action: 'save' | 'start' | 'export' | 'import', file?: File) {
    setBusy(true);
    setMessage('');
    try {
      const path = desktop ? '/account/backup' : '/workspace/' + action;
      if (action === 'save' || action === 'start') {
        const account = await api<Account>(path, { method: 'POST' });
        activate(account);
        setMessage(account.checkpoint_pending ? 'Backup pending. Try again.' : 'Profile backed up.');
        return;
      }
      const { ticket, url } = await api<{ ticket: string; url: string }>(path, { method: 'POST' });
      const response = await fetch(url, {
        method: 'POST', headers: { Authorization: 'Bearer ' + ticket },
        credentials: 'omit', redirect: 'error', body: file,
      });
      if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Transfer failed. Reload to check your profile.');
      if (setup) activate(await response.json());
      else {
        const a = document.createElement('a');
        a.href = URL.createObjectURL(await response.blob());
        a.download = 'private.careerprofile';
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 30000);
      }
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Transfer failed.');
    } finally {
      setBusy(false);
    }
  }

  return <section className={setup ? 'account-form' : 'settings-panel'}>
    {setup ? <>
      <h1>Set up your profile</h1>
      <p>Import your private file before starting. You can only import into an empty account.</p>
      <label>Import profile (up to 50 MB)<input type="file" accept=".careerprofile" disabled={busy}
        onChange={event => {
          const file = event.target.files?.[0];
          if (file) void run('import', file);
          event.target.value = '';
        }} /></label>
      <button disabled={busy} onClick={() => run('start')}>Start empty</button>
    </> : <>
      <h2>Private profile</h2>
      <p>{desktop ? 'Career Agent backs up your profile, résumé and job history. Sign in on a new computer to restore them. Your keys stay here.'
        : 'Downloads contain sensitive personal information. Store them securely.'}</p>
      <button disabled={busy} onClick={() => run('save')}>Back up now</button>
      {!desktop && <button disabled={busy} onClick={() => run('export')}>Download profile</button>}
    </>}
    <p role="status">{busy ? 'Working…' : message}</p>
  </section>;
}

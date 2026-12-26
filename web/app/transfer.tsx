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
  backup_locked?: boolean;
  backup_enabled?: boolean;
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

  if (account.backup_locked) return <section className="account-form">
    <h1>Restore your profile</h1>
    <p>Your backup is encrypted. Use the separate passphrase you chose in Settings. Your sign-in password cannot unlock it.</p>
    <EncryptedBackup account={account} activate={activate} />
  </section>;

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

function EncryptedBackup({ account, activate }: Session) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const restore = account.backup_locked;

  return <form className="private-backup" onSubmit={async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const passphrase = fields.get('passphrase');
    if (!restore && !account.backup_enabled && passphrase !== fields.get('repeat')) {
      setMessage('The passphrases do not match.');
      return;
    }
    if (!restore && !account.backup_enabled && !window.confirm(
      'Replace the previous cloud backup with this profile and its Workday passwords? Only your backup passphrase can restore the new copy.'
    )) return;
    setBusy(true);
    setMessage('');
    try {
      const path = restore ? '/account/restore' : account.backup_enabled ? '/workspace/save' : '/account/backup';
      const updated = await api<Account>(path, { method: 'POST', body: passphrase ? JSON.stringify({ passphrase }) : undefined });
      form.reset();
      activate(updated);
      setMessage('Profile backed up.');
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Transfer failed.');
    } finally {
      setBusy(false);
    }
  }}>
    {!restore && <p>{account.backup_enabled
      ? 'Encrypted backup is on until you sign out. Keep your passphrase safe for your next sign-in.'
      : 'Cloud backup is off for this session. Back up your profile, résumé, job history and Workday passwords with a separate passphrase. We check for changes every two minutes and at sign-out. This replaces the previous backup. We cannot recover your passphrase.'}</p>}
    {!account.backup_enabled && <>
      <label>Backup passphrase<input name="passphrase" type="password" required minLength={16} maxLength={256}
        placeholder="At least 16 characters" autoComplete="off" /></label>
      {!restore && <label>Repeat passphrase<input name="repeat" type="password" required autoComplete="off" /></label>}
    </>}
    <button disabled={busy}>{busy ? 'Working…' : restore ? 'Restore profile' : 'Back up now'}</button>
    {message && <p role="status">{message}</p>}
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
      const path = '/workspace/' + action;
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
      {desktop ? <EncryptedBackup {...session} /> : <>
        <p>Downloads contain sensitive personal information. Store them securely.</p>
        <button disabled={busy} onClick={() => run('save')}>Back up now</button>
        <button disabled={busy} onClick={() => run('export')}>Download profile</button>
      </>}
    </>}
    <p role="status">{busy ? 'Working…' : message}</p>
  </section>;
}

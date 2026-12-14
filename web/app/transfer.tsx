'use client';

import { useState } from 'react';
import { api } from './api';

export const hosted = process.env.NEXT_PUBLIC_CAREER_HOSTED === '1';
export type Account = { name: string; binding: string; needs_profile?: boolean; checkpoint_pending?: boolean };

export function Transfer({ activate }: { activate?: (account: Account) => void }) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  if (!hosted) return null;

  async function run(action: 'save' | 'start' | 'export' | 'import', file?: File) {
    setBusy(true);
    setMessage('');
    try {
      const path = '/workspace/' + action;
      if (action === 'save' || action === 'start') {
        const account = await api<Account>(path, { method: 'POST' });
        if (activate) activate(account);
        else setMessage('Profile backed up.');
        return;
      }
      const { ticket, url } = await api<{ ticket: string; url: string }>(path, { method: 'POST' });
      const response = await fetch(url, {
        method: 'POST', headers: { Authorization: 'Bearer ' + ticket },
        credentials: 'omit', redirect: 'error', body: file,
      });
      if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Transfer failed. Reload to check your profile.');
      if (activate) activate(await response.json());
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

  return <section className={activate ? 'account-form' : 'settings-panel'}>
    {activate ? <>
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
      <p>Downloads contain sensitive personal information. Store them securely.</p>
      <button disabled={busy} onClick={() => run('save')}>Back up now</button>
      <button disabled={busy} onClick={() => run('export')}>Download profile</button>
    </>}
    <p role="status">{busy ? 'Working…' : message}</p>
  </section>;
}

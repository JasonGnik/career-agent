'use client';

import { LoadState } from './load-state';
import { useEffect, useState, type ReactNode } from 'react';

export function LocalAccess({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState<boolean>();
  const [error, setError] = useState('');

  useEffect(() => {
    fetch('/api/health').then(response => setReady(response.ok)).catch(() => setReady(false));
  }, []);

  if (ready) return children;
  if (ready === undefined) return <main><LoadState subject="your workspace" /></main>;
  return <main className="landing"><form className="account-form" onSubmit={async event => {
    event.preventDefault();
    const code = String(new FormData(event.currentTarget).get('code'));
    try {
      const response = await fetch('/api/local/unlock', { method: 'POST', headers: { 'x-career-bootstrap': code } });
      if (response.ok) setReady(true);
      else setError('Check your passphrase. After five tries or ten minutes, restart Career Agent for a new one.');
    } catch {
      setError('Can’t reach your workspace. Make sure Career Agent is running on this computer and try again.');
    }
  }}>
    <title>Open workspace · Career Agent</title>
    <h1>Open Career Agent</h1>
    <label>One-time passphrase from your terminal
      <input name="code" type="password" autoComplete="one-time-code" required />
    </label>
    {error && <p role="alert">{error}</p>}
    <button className="primary-button">Open workspace</button>
  </form></main>;
}

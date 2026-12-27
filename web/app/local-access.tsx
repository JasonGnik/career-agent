'use client';

import { useEffect, useState, type ReactNode } from 'react';

export function LocalAccess({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState<boolean>();
  const [error, setError] = useState('');

  useEffect(() => {
    fetch('/api/health').then(response => setReady(response.ok)).catch(() => setReady(false));
  }, []);

  if (ready) return children;
  if (ready === undefined) return null;
  return <main className="landing"><form className="account-form" onSubmit={async event => {
    event.preventDefault();
    const code = String(new FormData(event.currentTarget).get('code'));
    try {
      const response = await fetch('/api/local/unlock', { method: 'POST', headers: { 'x-career-bootstrap': code } });
      if (response.ok) setReady(true);
      else setError('Check the passphrase. After five tries or ten minutes, restart scripts/dev.py.');
    } catch {
      setError('Cannot reach the local API. Check that scripts/dev.py is running.');
    }
  }}>
    <h1>Open local workspace</h1>
    <label>One-time passphrase from your terminal
      <input name="code" type="password" autoComplete="one-time-code" required />
    </label>
    {error && <p role="alert">{error}</p>}
    <button className="primary-button">Open workspace</button>
  </form></main>;
}

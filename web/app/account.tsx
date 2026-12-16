'use client';

import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';
import { AgentTools } from './agent-tools';
import { api, ApiError, bindAccount } from './api';

import { hosted, Transfer, type Account } from './transfer';
const Active = createContext('');

export function AccountMenu() {
  const name = useContext(Active);
  if (!name) return null;
  return <button className="account-menu" onClick={async () => {
    await api('/account/logout', { method: 'POST' });
    const tabs = new BroadcastChannel('career-account');
    tabs.postMessage('logout');
    tabs.close();
    window.location.replace('/');
  }}>{name} · Sign out</button>;
}

export function AccountGate({ children }: { children: ReactNode }) {
  const [user, setUser] = useState('');
  const [profile, setProfile] = useState<Account>();
  const [submitting, setSubmitting] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [register, setRegister] = useState(false);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState('');

  function activate(account: Account) {
    bindAccount(account.binding);
    setUser(account.name);
    setProfile(account);
  }

  useEffect(() => {
    const tabs = new BroadcastChannel('career-account');
    tabs.onmessage = () => window.location.replace('/');
    api<Account>('/account').then(activate).catch(e => {
      if (!(e instanceof ApiError && e.status === 401)) setError('Cannot reach the account server.');
    }).finally(() => setBusy(false));
    return () => tabs.close();
  }, []);

  if (user) return <Active.Provider value={user}> {profile?.needs_profile ?
    <main className="landing"><Transfer activate={activate} /><AccountMenu /></main> :
    <>{profile?.checkpoint_pending && <p role="alert">Backup pending. Retry in Settings.</p>}<AgentTools />{children}</>}</Active.Provider>;
  const action = register ? 'Create account' : 'Sign in';
  return <main className="landing">
    <form className="account-form" onSubmit={async event => {
      event.preventDefault();
      const values = Object.fromEntries(new FormData(event.currentTarget));
      setSubmitting(true);
      setBusy(true);
      setError('');
      try {
        activate(await api<Account>(register ? '/account/register' : '/account/login', {
          method: 'POST', body: JSON.stringify(values),
        }));
      } catch (e) {
        setError(e instanceof Error ? e.message : 'Could not sign in.');
      } finally {
        setBusy(false);
        setSubmitting(false);
      }
    }}>
      <span className="brand"><span className="brand-mark" aria-hidden />Career Agent</span>
      <h1>{action}</h1>
      <p>{hosted ? 'Use your email and password to open a private workspace.' : register ? 'Your profile, files and job history stay on this computer.' : 'Open your local workspace.'}</p>
      <label>{hosted ? 'Email' : 'Username'}<input type={hosted ? 'email' : 'text'} required name="name" autoComplete="username" autoCapitalize="none" maxLength={hosted ? 254 : 64} /></label>
      {register && !hosted && <p>Start with a lowercase letter or number. You can also use hyphens and underscores.</p>}
      <label>Password<input required name="password" type={showPassword ? 'text' : 'password'} minLength={12} maxLength={256}
        autoComplete={register ? 'new-password' : 'current-password'} /></label>
      <label className="reveal-password"><input type="checkbox" checked={showPassword}
        onChange={e => setShowPassword(e.target.checked)} /> Show password</label>
      {register && <p>Use at least 12 characters. Save this password in your password manager.</p>}
      {error && <p role="alert">{error}</p>}
      <button className="primary-button" disabled={busy}>{submitting ? register ? 'Creating account…' : 'Signing in…' : action}</button>
      <button type="button" disabled={busy} onClick={() => { setError(''); setShowPassword(false); setRegister(!register); }}>
        {register ? 'Back to sign in' : 'Create account'}
      </button>
    </form>
  </main>;
}

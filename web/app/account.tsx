'use client';

import { useContext, useEffect, useState, type ReactNode } from 'react';
import { AgentTools } from './agent-tools';
import { api, ApiError, bindAccount } from './api';
import { Active, desktop, hosted, ImportAccount, Transfer, type Account } from './transfer';

declare global {
  interface Window {
    careerGoogle: {
      signIn(): Promise<{ auth_code: string; code_verifier: string } | { error: string }>;
      cancel(): void;
      focus(): void;
    };
  }
}

const signInPage = desktop ? '/?sign-in' : '/';

export function AccountMenu() {
  const name = useContext(Active)?.account.name;
  const [error, setError] = useState(false);
  if (!name) return null;
  return <>{error && <span role="alert">Could not sign out. Try again.</span>}
    <button className="account-menu" onClick={async () => {
      let destination = signInPage;
      try {
        const result = await api<{ checkpoint_pending?: boolean }>('/account/logout', { method: 'POST' });
        if (desktop && result.checkpoint_pending) destination += '&backup-pending';
      } catch {
        setError(true);
        return;
      }
      if (!desktop) {
        const tabs = new BroadcastChannel('career-account');
        tabs.postMessage('logout');
        tabs.close();
      }
      window.location.replace(destination);
    }}>{name} · Sign out</button></>;
}

const actions = { register: 'Create account', login: 'Sign in' };
type Action = keyof typeof actions;

export function AccountGate({ children }: { children: ReactNode }) {
  const [profile, setProfile] = useState<Account>();
  const [action, setAction] = useState<Action>(desktop ? 'register' : 'login');
  const [showPassword, setShowPassword] = useState(false);
  const [pending, setPending] = useState<'browser' | 'request' | null>('request');
  const busy = pending !== null;
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [name, setName] = useState('');

  function activate(account: Account) {
    bindAccount(account.binding);
    setProfile(account);
  }

  function choose(next: Action, message = '') {
    setAction(next);
    setShowPassword(false);
    setError('');
    setNotice(message);
  }

  useEffect(() => {
    const tabs = desktop ? null : new BroadcastChannel('career-account');
    if (tabs) tabs.onmessage = () => window.location.replace(signInPage);
    const query = new URLSearchParams(location.search);
    if (desktop && query.has('sign-in')) choose('login', query.has('backup-pending')
      ? 'Signed out. The latest changes are only on this computer. Sign in here and retry backup in Settings when searches finish.'
      : '');
    api<Account>('/account').then(activate).catch(e => {
      if (!(e instanceof ApiError && e.status === 401)) setError('Cannot reach the account server. Try again.');
    }).finally(() => setPending(null));
    return () => tabs?.close();
  }, []);

  if (profile) return <Active.Provider value={{ account: profile, activate }}>{profile.needs_profile ?
    <main className="landing">{desktop ?
      <ImportAccount account={profile} activate={activate} /> : <Transfer />}
      <AccountMenu />
    </main> :
    <>
      {profile.checkpoint_pending && <p role="alert">Backup pending. Retry in Settings.</p>}
      <AgentTools />{children}
    </>}</Active.Provider>;

  async function authenticate(form?: FormData) {
    setPending(form ? 'request' : 'browser');
    setError('');
    setNotice('');
    try {
      const credentials = form ? { name, password: form.get('password') } : await window.careerGoogle.signIn();
      if ('error' in credentials) {
        setError(credentials.error);
        return;
      }
      setPending('request');
      const path = form ? '/account/' + action : '/account/google';
      activate(await api<Account>(path, { method: 'POST', body: JSON.stringify(credentials) }));
      if (!form) window.careerGoogle.focus();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not sign in. Try again.');
    } finally {
      setPending(null);
    }
  }

  const email = desktop || hosted;
  const newPassword = action === 'register';
  return <main className="landing account-entry">
    <form key={action} className="account-form" onSubmit={event => {
      event.preventDefault();
      void authenticate(new FormData(event.currentTarget));
    }}>
      <span className="brand"><span className="brand-mark" aria-hidden />Career Agent</span>
      <h1>{actions[action]}</h1>
      {desktop ? <>
        {newPassword && <p>Your private account backs up your profile, résumé and job history.</p>}
        {pending === 'browser' ? <div className="google-pending">
          <p role="status">Continue in your browser.</p>
          <button type="button" onClick={() => window.careerGoogle.cancel()}>Cancel</button>
        </div> : <button type="button" className="google-button" disabled={busy} onClick={() => authenticate()}>
          <img src="/google.png" width="20" alt="" /> Continue with Google
        </button>}
        <span className="account-divider">or</span>
      </> : email ? <p>Use your email and password to open your private workspace.</p>
        : <p>{newPassword ? 'Your profile, files and job history stay on this computer.' : 'Open your local workspace.'}</p>}
      {error && <p role="alert">{error}</p>}
      <label>{email ? 'Email' : 'Username'}<input type={email ? 'email' : 'text'} required name="name"
        value={name} onChange={event => setName(event.target.value)} readOnly={busy}
        autoComplete="username" autoCapitalize="none" maxLength={email ? 254 : 64} /></label>
      {newPassword && !email && <p>Start with a lowercase letter or number. You can also use hyphens and underscores.</p>}
      <label>Password
        <input required name="password" readOnly={busy} type={showPassword ? 'text' : 'password'} minLength={12} maxLength={256}
          autoComplete={newPassword ? 'new-password' : 'current-password'} aria-describedby={newPassword ? 'password-help' : undefined} />
      </label>
      <div className="password-options">
        {newPassword && <p id="password-help">Use at least 12 characters.</p>}
        <label className="reveal-password"><input type="checkbox" checked={showPassword}
          onChange={e => setShowPassword(e.target.checked)} /> Show password</label>
      </div>
      {notice && <p role="status">{notice}</p>}
      <button className="primary-button" disabled={busy}>{pending === 'request' ? 'Please wait…' : actions[action]}</button>
      <button type="button" disabled={busy} onClick={() => choose(newPassword ? 'login' : 'register')}>
        {newPassword ? (desktop ? 'Sign in' : 'Back to sign in') : 'Create account'}
      </button>
    </form>
  </main>;
}

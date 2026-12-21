'use client';

import { useContext, useEffect, useState, type ReactNode } from 'react';
import { AgentTools } from './agent-tools';
import { api, ApiError, bindAccount } from './api';
import { Active, desktop, hosted, ImportAccount, Transfer, type Account } from './transfer';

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

const actions = {
  register: 'Create account', login: 'Sign in', verify: 'Confirm email',
  recover: 'Send reset code', reset: 'Reset password',
};
type Action = keyof typeof actions;

export function AccountGate({ children }: { children: ReactNode }) {
  const [profile, setProfile] = useState<Account>();
  const [action, setAction] = useState<Action>(desktop ? 'register' : 'login');
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState(true);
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
    }).finally(() => setBusy(false));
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

  async function authenticate(step: Action | 'resend', body: string) {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const path = '/account/' + step;
      const request = { method: 'POST', body };
      if (step === 'recover' || step === 'reset' || step === 'resend') {
        await api(path, request);
        if (step === 'recover') choose('reset');
        if (step === 'reset') choose('login', 'Password changed. Sign in with your new password.');
        if (step === 'resend') choose('verify', 'Check your email for a new confirmation code.');
        return;
      }
      const result = await api<Account | { confirmation_required: true }>(path, request);
      if ('confirmation_required' in result) choose('verify');
      else activate(result);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Cannot reach the account server. Try again.');
    } finally {
      setBusy(false);
    }
  }

  const email = desktop || hosted;
  const code = action === 'verify' || action === 'reset';
  const newPassword = action === 'register' || action === 'reset';
  return <main className="landing">
    <form key={action} className="account-form" onSubmit={async event => {
      event.preventDefault();
      void authenticate(action, JSON.stringify(Object.fromEntries(new FormData(event.currentTarget))));
    }}>
      <span className="brand"><span className="brand-mark" aria-hidden />Career Agent</span>
      <h1>{actions[action]}</h1>
      {code ? <p>Enter the {action === 'verify' ? 'confirmation' : 'reset'} code from your email.</p>
        : action === 'recover' ? <p>Enter your email to receive a password reset code.</p>
        : desktop && action === 'register' ? <p>Find jobs and review each application. Career Agent backs up your profile, résumé and job history to your private account.</p>
        : email ? <p>Use your email and password to open your private workspace.</p>
        : <p>{newPassword ? 'Your profile, files and job history stay on this computer.' : 'Open your local workspace.'}</p>}
      <label>{email ? 'Email' : 'Username'}<input type={email ? 'email' : 'text'} required name="name"
        value={name} onChange={event => setName(event.target.value)} readOnly={busy}
        autoComplete="username" autoCapitalize="none" maxLength={email ? 254 : 64} /></label>
      {newPassword && !email && <p>Start with a lowercase letter or number. You can also use hyphens and underscores.</p>}
      {code && <label>{action === 'verify' ? 'Confirmation code' : 'Reset code'}
        <input required name="token" autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]+" /></label>}
      {action !== 'recover' && action !== 'verify' && <>
        <label>{action === 'reset' ? 'New password' : 'Password'}
          <input required name="password" type={showPassword ? 'text' : 'password'} minLength={12} maxLength={256}
            autoComplete={newPassword ? 'new-password' : 'current-password'} aria-describedby={newPassword ? 'password-help' : undefined} />
        </label>
        {newPassword && <p id="password-help">Use at least 12 characters.</p>}
        <label className="reveal-password"><input type="checkbox" checked={showPassword}
          onChange={e => setShowPassword(e.target.checked)} /> Show password</label>
      </>}
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      <button className="primary-button" disabled={busy}>{busy ? 'Please wait…' : actions[action]}</button>
      <div className="account-links">
        {action === 'login' ? <>
          <button type="button" disabled={busy} onClick={() => choose('register')}>Create account</button>
          {desktop && <button type="button" disabled={busy} onClick={() => choose('recover')}>Forgot password?</button>}
        </> : <button type="button" disabled={busy} onClick={() => choose('login')}>{desktop ? 'Sign in' : 'Back to sign in'}</button>}
        {desktop && action === 'register' && <button type="button" disabled={busy} onClick={() => choose('verify')}>I have a code</button>}
        {action === 'verify' && <button type="button" disabled={busy || !name}
          onClick={() => authenticate('resend', JSON.stringify({ name }))}>Send a new code</button>}
        {action === 'reset' && <button type="button" disabled={busy} onClick={() => choose('recover')}>Request a new code</button>}
      </div>
    </form>
  </main>;
}

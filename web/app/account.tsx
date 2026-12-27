'use client';

import { useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { resetCredentials } from './password-reset';
import { AgentTools } from './agent-tools';
import { api, ApiError, bindAccount } from './api';
import { Active, desktop, hosted, ImportAccount, Transfer, type Account } from './transfer';

declare global {
  interface Window {
    reportProblem(): void;
    careerGoogle: {
      signIn(): Promise<{ id_token: string; nonce: string } | { auth_code: string; code_verifier: string } | { error: string }>;
      cancel(): void;
      focus(): void;
    };
  }
}

const signInPage = desktop ? '/?sign-in' : '/';

export function ReportProblem() {
  return desktop && <button type="button" onClick={() => window.reportProblem()}>Report a problem</button>;
}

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
  register: 'Create account',
  login: 'Sign in',
  forgot: 'Send code',
  reset: 'Reset password and sign in',
};
type Action = keyof typeof actions;

export function AccountGate({ children }: { children: ReactNode }) {
  const [profile, setProfile] = useState<Account>();
  const [action, setAction] = useState<Action>(desktop ? 'register' : 'login');
  const [showPassword, setShowPassword] = useState(false);
  const [pending, setPending] = useState<'browser' | 'request' | 'send' | null>('request');
  const busy = pending !== null;
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [name, setName] = useState('');
  const codeInput = useRef<HTMLInputElement>(null);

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
    if (desktop && query.has('account-deleted')) choose('login', 'Account deleted. This computer’s profile has been erased.');
    else if (desktop && query.has('sign-in')) choose('login', query.has('backup-pending')
      ? 'Signed out. The latest changes are only on this computer. Sign in here and retry backup in Settings when searches finish.'
      : '');
    api<Account>('/account').then(activate).catch(e => {
      if (!(e instanceof ApiError && e.status === 401)) setError('Cannot reach the account server. Try again.');
    }).finally(() => setPending(null));
    return () => tabs?.close();
  }, []);

  if (profile) return <Active.Provider value={{ account: profile, activate }}>{profile.needs_profile || profile.erase_pending ?
    <main className="landing">{desktop && !profile.erase_pending ?
      <ImportAccount account={profile} activate={activate} /> : <Transfer />}
      {!profile.account_deleted && <AccountMenu />}
    </main> :
    <>
      {profile.checkpoint_pending && <p role="alert">Backup pending. Retry in Settings.</p>}
      <AgentTools />{children}
    </>}</Active.Provider>;

  const forgot = action === 'forgot';
  const reset = action === 'reset';
  const email = desktop || hosted;
  const newPassword = action === 'register' || reset;
  const recovery = forgot || reset;

  async function sendCode() {
    setPending('send');
    setError('');
    setNotice('');
    try {
      await api('/account/forgot', { method: 'POST', body: JSON.stringify({ name }) });
      choose('reset', reset ? 'Use the latest code in your inbox. Allow a minute for it to arrive.' : '');
      codeInput.current?.select();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not send a code. Check your connection and try again.');
    } finally {
      setPending(null);
    }
  }

  async function authenticate(form?: FormData) {
    setPending(form ? 'request' : 'browser');
    setError('');
    setNotice('');
    try {
      const credentials = !form ? await window.careerGoogle.signIn()
        : reset ? resetCredentials(name, form) : { name, password: form.get('password') };
      if ('error' in credentials && credentials.error) {
        if ('field' in credentials && credentials.field === 'code') codeInput.current?.select();
        setError(credentials.error);
        return;
      }
      setPending('request');
      const path = form ? '/account/' + action : '/account/google';
      activate(await api<Account>(path, { method: 'POST', body: JSON.stringify(credentials) }));
      if (!form) window.careerGoogle.focus();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : reset
        ? 'Could not confirm the reset. Try signing in with your new password.' : 'Could not sign in. Try again.');
    } finally {
      setPending(null);
    }
  }

  return <main className="landing account-entry">
    <form key={action} className={recovery ? 'account-form recovery' : 'account-form'} onSubmit={event => {
      event.preventDefault();
      if (forgot) void sendCode();
      else void authenticate(new FormData(event.currentTarget));
    }}>
      <img src="/wordmark-white.svg" alt="Career Agent" width="112" height="54" />
      <h1>{forgot ? 'Reset password' : reset ? 'Check your email' : actions[action]}</h1>
      {forgot && <p>Enter your account email to get a reset code. If you use Google, go back and choose Continue with Google.</p>}
      {reset && <p>If there's an account for <strong>{name}</strong>, look for a code from Career Agent. Check your spam folder too.</p>}
      {!recovery && (desktop ? <>
        {newPassword && <p>Your profile stays on this computer unless you enable encrypted backup in Settings.</p>}
        {pending === 'browser' ? <div className="google-pending">
          <p role="status">Continue in your browser.</p>
          <button type="button" onClick={() => window.careerGoogle.cancel()}>Cancel</button>
        </div> : <button type="button" className="google-button" disabled={busy} onClick={() => authenticate()}>
          <img src="/google.png" width="20" alt="" /> Continue with Google
        </button>}
        <span className="account-divider">or</span>
      </> : email ? <p>Use your email and password to open your private workspace.</p>
        : <p>{newPassword ? 'Your profile, files and job history stay on this computer.' : 'Open your local workspace.'}</p>)}
      {error && <p role="alert">{error}</p>}
      {reset ? <label>Reset code
        <input required ref={codeInput} name="code" inputMode="numeric" autoComplete="one-time-code" autoFocus readOnly={busy} />
      </label> : <label>{email ? 'Email' : 'Username'}<input type={email ? 'email' : 'text'} required name="name" autoFocus={forgot}
        value={name} onChange={event => setName(event.target.value)} readOnly={busy}
        autoComplete="username" autoCapitalize="none" maxLength={email ? 254 : 64} /></label>}
      {!forgot && <>
        {newPassword && !email && <p>Start with a lowercase letter or number. You can also use hyphens and underscores.</p>}
        <label>{reset ? 'New password' : 'Password'}
          <input required name="password" readOnly={busy} type={showPassword ? 'text' : 'password'} minLength={reset ? undefined : 12} maxLength={256}
            autoComplete={newPassword ? 'new-password' : 'current-password'} aria-describedby={newPassword ? 'password-help' : undefined} />
        </label>
        <div className="password-options">
          {desktop && action === 'login' && <button type="button" disabled={busy} onClick={() => choose('forgot')}>Forgot password?</button>}
          {newPassword && <p id="password-help">Use at least 12 characters.</p>}
          <label className="reveal-password"><input type="checkbox" checked={showPassword}
            onChange={e => setShowPassword(e.target.checked)} /> Show password</label>
        </div>
      </>}
      {notice && <p role="status">{notice}</p>}
      <button className="primary-button" disabled={busy}>{pending === 'request' ? 'Please wait…' :
        forgot && pending === 'send' ? 'Sending…' : actions[action]}</button>
      {recovery ? <div className="recovery-links">
        {reset && <>
          <button type="button" disabled={busy} onClick={sendCode}>{pending === 'send' ? 'Sending…' : 'Resend code'}</button>
          <button type="button" disabled={busy} onClick={() => choose('forgot')}>Change email</button>
        </>}
        <button type="button" disabled={busy} onClick={() => choose('login')}>Back to sign in</button>
      </div> : <div className="recovery-links">
        <button type="button" disabled={busy} onClick={() => choose(newPassword ? 'login' : 'register')}>
          {newPassword ? (desktop ? 'Sign in' : 'Back to sign in') : 'Create account'}
        </button>
        <ReportProblem />
      </div>}
    </form>
  </main>;
}

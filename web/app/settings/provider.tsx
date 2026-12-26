import { useEffect, useRef, useState, type FormEvent } from 'react';
import { ArrowUpRight } from 'lucide-react';
import { api, ApiError } from '../api';

const accounts = !!process.env.NEXT_PUBLIC_CAREER_ACCOUNTS;
const providers = { anthropic: 'Anthropic', openai: 'OpenAI', gemini: 'Gemini', codex: 'Codex CLI', claude: 'Claude Code CLI' };
const dashboards = {
  anthropic: {
    name: 'Claude Console', url: 'https://platform.claude.com/keys/api-keys', action: 'Create key',
    billing: 'Sign in. Add credits if needed. Claude plans don’t cover API use.',
  },
  openai: {
    name: 'OpenAI Platform', url: 'https://platform.openai.com/api-keys', action: 'Create new secret key',
    billing: 'Sign in. Add credits if needed. ChatGPT plans don’t cover API use.',
  },
  gemini: {
    name: 'Google AI Studio', url: 'https://aistudio.google.com/apikey', action: 'Create API key',
    billing: <>Sign in with Google. To protect your résumé, use a project with Google Cloud billing turned on. <a href="https://aistudio.google.com/docs/terms#data-use-unpaid" target="_blank" rel="noreferrer">Google’s terms</a></>,
  },
};

const keyNames = { anthropic: providers.anthropic, openai: providers.openai, gemini: providers.gemini, meta_model: 'Meta Muse' };
type KeyName = keyof typeof keyNames;
type KeyAction = 'connect' | 'verify' | 'save';

export type Settings = {
  answer_provider?: 'anthropic' | 'meta';
  answer_effort?: 'low' | 'medium';
  meta_model_key_set?: boolean;
  model: string;
  codex_available: boolean;
  codex_model: string;
  model_provider: keyof typeof providers | null;
  openai_model: string;
  openai_key_set: boolean;
  gemini_model: string;
  gemini_key_set: boolean;
  anthropic_key_set: boolean;
  anthropic_console_available: boolean;
  anthropic_console_connected: boolean;
  run_cap_usd: number | null;
  total_cap_usd: number | null;
  input_rate: number | null;
  output_rate: number | null;
  locked: string[];
  read_only: boolean;
  live_enabled: boolean;
  submit_enabled: boolean;
  submit_switch_available?: boolean;
  gmail_connected: boolean;
  gmail_configured: boolean;
  gmail_provider: 'direct' | 'composio';
  composio_configured: boolean;
};

export function hasProvider(settings: Settings) {
  const provider = settings.model_provider;
  if (provider === 'claude' || provider === 'codex') return true;
  return !!provider && (settings[`${provider}_key_set`] || (provider === 'anthropic' && settings.anthropic_console_connected));
}

export function useSettings() {
  const [settings, setSettings] = useState<Settings>();
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    api<Settings>('/settings')
      .then(result => { if (active) setSettings(result); })
      .catch(err => { if (active) setError(err.message); });
    return () => { active = false; };
  }, []);
  return { settings, setSettings, error };
}

function CliStatus() {
  const [codes, setCodes] = useState<Record<string, string>>();
  useEffect(() => {
    const controller = new AbortController();
    api<Record<string, string>>('/settings/cli', {signal: controller.signal})
      .then(setCodes).catch(() => {});
    return () => controller.abort();
  }, []);
  if (!codes) return <p className="cli-loading" aria-hidden />;
  return <p>{(['codex', 'claude'] as const).map(name =>
    <span key={name} className={codes[name] === 'ok' ? 'connected' : ''} style={{display:'block'}}>{providers[name]} · {
      codes[name] === 'ok' ? 'Signed in' : codes[name] === 'missing_cli' ? 'Not installed' :
      codes[name] === 'unauthenticated_cli' ? 'Sign in required' : 'Check connection'
    }</span>)}</p>;
}

type Amount = 'run_cap_usd' | 'total_cap_usd' | 'input_rate' | 'output_rate';
type Feedback = { ok: boolean; message: string };
type BrowserProvider = 'anthropic' | 'codex';
type SignIn = { provider: BrowserProvider; id: string; url: string };
type SignInStart = { status: 'signed_in' } | ({ status: 'pending' } & Omit<SignIn, 'provider'>);

function ApiKeys({ settings, provider, disabled, setup, submit }: {
  settings: Settings;
  provider: Settings['model_provider'];
  disabled: boolean;
  setup: boolean;
  submit: (key: KeyName, value: string, action: KeyAction) => Promise<void>;
}) {
  const locked = settings.locked.includes('model_provider');
  const fresh = !hasProvider(settings) && settings.live_enabled && !settings.read_only;
  const recommend = fresh && !settings.locked.includes('anthropic_api_key') && (!locked || provider === 'anthropic');
  const [editing, setEditing] = useState<KeyName | undefined>(recommend ? 'anthropic' : undefined);
  const [error, setError] = useState('');
  const [savedMessage, setSavedMessage] = useState('');
  const trigger = useRef<HTMLButtonElement | null>(null);

  const mode: KeyAction = editing === 'meta_model' || !settings.live_enabled ? 'save'
    : editing === provider || (fresh && !locked) ? 'connect' : locked ? 'save' : 'verify';

  function close() {
    setEditing(undefined);
    setError('');
    requestAnimationFrame(() => trigger.current?.focus());
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const key = new FormData(event.currentTarget).get('key');
    if (!editing || typeof key !== 'string' || !key.trim()) return;
    setError('');
    try {
      await submit(editing, key.trim(), mode);
      setSavedMessage(mode === 'connect' ? `${keyNames[editing]} connected.` : `${keyNames[editing]} key saved.`);
      close();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Couldn’t reach Career Agent. Check your connection and try again.');
    }
  }

  return <fieldset className="api-keys" disabled={disabled}>
    <legend className="sr-only">API keys</legend>
    {(Object.keys(keyNames) as KeyName[]).map(name => {
      if (setup && name === 'meta_model') return null;
      const saved = settings[`${name}_key_set`];
      const managed = settings.locked.includes(`${name}_api_key`) || settings.read_only;
      const label = keyNames[name];
      const dashboard = name !== 'meta_model' && dashboards[name];
      const action = editing === name ? 'Close' : saved ? 'Replace' : 'Add';
      return <div className="api-key" role="group" aria-label={label + ' API key'} key={name}>
        <span>{label}{name === 'meta_model' && <small>Ember 1.1</small>}{name === 'anthropic' && recommend && <small>Recommended</small>}</span>
        <strong aria-live="polite" className={saved ? 'connected' : ''}>{saved ? 'Key set' : 'Not set'}</strong>
        {managed ? <span className="managed">Managed</span> :
          <button type="button" aria-label={`${action} ${label} key`} aria-expanded={editing === name}
            onClick={event => {
              if (editing === name) return close();
              trigger.current = event.currentTarget;
              setSavedMessage('');
              setError('');
              setEditing(name);
            }}>{action}</button>}
        {editing === name && <form className="settings-fields" onSubmit={save}
          onKeyDown={e => { if (e.key === 'Escape' && !disabled) close(); }}>
          {dashboard && <>
            <a className="primary-button" href={dashboard.url} target="_blank" rel="noreferrer">
              Open {dashboard.name} <ArrowUpRight size={16} aria-hidden />
            </a>
            <ol>
              <li>{dashboard.billing}</li>
              <li>Choose <strong>{dashboard.action}</strong>, name it “Career Agent” and copy the private code it shows.</li>
              <li>{mode === 'connect' ? 'Paste it here to check the key and connect automatically.'
                : mode === 'verify' ? 'Paste it here to check and save it without changing your provider.'
                : 'Paste it here and choose Save key. This workspace skips the connection check.'}</li>
            </ol>
            {name !== 'anthropic' && !settings.anthropic_key_set && !settings.meta_model_key_set &&
              <p>Drafting answers in Review needs a separate Anthropic or Meta key.</p>}
          </>}
          {name === 'meta_model' && <p>Saving this key keeps your current Review answer provider.</p>}
          {name === 'anthropic' && settings.anthropic_console_connected && <p>Saving an API key replaces your Claude Console sign-in.</p>}
          <div className="settings-actions">
            <label htmlFor="provider-key">{name === 'meta_model' ? 'Meta API key' : `Paste your ${label} API key`}</label>
            <input id="provider-key" name="key" type="password" autoFocus={!!trigger.current} required autoComplete="new-password" spellCheck={false} placeholder="Paste API key"
              onPaste={event => {
                if (mode === 'save') return;
                event.preventDefault();
                event.currentTarget.value = event.clipboardData.getData('text').trim();
                event.currentTarget.form?.requestSubmit();
              }} />
            <button type="submit">{disabled ? 'Checking…' : mode === 'connect' ? `Connect ${label}` : 'Save key'}</button>
          </div>
          {error && <p role="alert">{error}</p>}
        </form>}
      </div>;
    })}
    {savedMessage && <p role="status" className="connected">{savedMessage}</p>}
  </fieldset>;
}

export function ProviderForm({ settings, onSettings, setup = false }: {
  settings: Settings; onSettings: (result: Settings) => void; setup?: boolean;
}) {
  const [answerProvider, setAnswerProvider] = useState(settings.answer_provider ?? 'anthropic');
  const [provider, setProvider] = useState(settings.model_provider);
  const [busy, setBusy] = useState<'test' | 'save' | 'connect'>();
  const [feedback, setFeedback] = useState<Feedback>();
  const [signIn, setSignIn] = useState<SignIn>();
  const locked = (name: string) => settings.locked.includes(name);
  const apiProvider = provider && provider in dashboards ? provider as keyof typeof dashboards : undefined;
  const saved = apiProvider && settings[`${apiProvider}_key_set`];
  const switching = provider !== settings.model_provider;
  const consoleConnected = provider === 'anthropic' && settings.anthropic_console_connected;
  const activeConnection = provider === settings.model_provider && (saved || consoleConnected);

  useEffect(() => {
    if (!signIn || provider !== signIn.provider) return;
    const service = provider === 'codex' ? 'ChatGPT' : 'Claude Console';
    const path = `/settings/${provider}/sign-in/${signIn.id}`;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const options = { signal: controller.signal };
        const { status } = await api<{ status: string }>(path, options);
        if (controller.signal.aborted) return;
        if (status === 'pending') {
          timer = setTimeout(poll, 900);
          return;
        }
        if (status !== 'signed_in') throw new Error(`${service} sign-in did not finish. Try again.`);
        const result = provider === 'codex'
          ? await api<Settings>('/settings/connect', {
            ...options, method: 'POST', body: JSON.stringify({ model_provider: 'codex' }),
          })
          : await api<Settings>(`${path}/activate`, { ...options, method: 'POST' });
        if (controller.signal.aborted) return;
        onSettings(result);
        setSignIn(undefined);
        setFeedback({ ok: true, message: provider === 'codex' ? 'Codex CLI connected.' : 'Anthropic connected.' });
      } catch (err) {
        if (controller.signal.aborted) return;
        setSignIn(undefined);
        setFeedback({ ok: false, message: (err as Error).message });
      }
    }
    timer = setTimeout(poll, 400);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [signIn, provider, onSettings]);

  async function saveKey(key: KeyName, value: string, mode: KeyAction) {
    setFeedback(undefined);
    setBusy(mode === 'connect' ? 'connect' : 'save');
    try {
      const changes = { [`${key}_api_key`]: value };
      const body = JSON.stringify({ ...changes, model_provider: locked('model_provider') ? undefined : key });
      if (mode === 'verify') {
        const check = await api<Feedback>('/settings/test', { method: 'POST', body });
        if (!check.ok) throw new ApiError(409, check.message);
      }
      const result = mode === 'connect'
        ? await api<Settings>('/settings/connect', { method: 'POST', body })
        : await api<Settings>('/settings', { method: 'PATCH', body: JSON.stringify(changes) });
      if (mode === 'connect') setProvider(result.model_provider);
      onSettings(result);
    } finally {
      setBusy(undefined);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const action = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') ?? 'connect';
    const browserProvider: BrowserProvider | undefined = action === 'console' ? 'anthropic'
      : action === 'connect' && provider === 'codex' && !locked('model_provider') ? 'codex' : undefined;
    const installed = browserProvider === 'codex' ? settings.codex_available : settings.anthropic_console_available;
    const popup = browserProvider && installed ? window.open('', '_blank') : null;
    if (popup) popup.opener = null;
    const changes: Record<string, string | number> = {};
    for (const [key, value] of new FormData(form)) {
      if (typeof value !== 'string' || !value.trim()) continue;
      if (action !== 'save' && key !== 'model_provider') continue;
      if (key === 'answer_provider' && value === (settings.answer_provider ?? 'anthropic')) continue;
      if (key === 'answer_effort' && value === (settings.answer_effort ?? 'low')) continue;
      changes[key] = key.endsWith('_usd') || key.endsWith('_rate') ? Number(value) : value.trim();
    }
    setBusy(action === 'test' || action === 'save' ? action : 'connect');
    setFeedback(undefined);
    try {
      const body = JSON.stringify(changes);
      if (browserProvider) {
        const result = await api<SignInStart>(`/settings/${browserProvider}/sign-in`, { method: 'POST' });
        if (result.status === 'pending') {
          if (popup && !popup.closed) popup.location.replace(result.url);
          setSignIn({ ...result, provider: browserProvider });
          return;
        }
        popup?.close();
      }
      if (action === 'test') {
        const result = await api<Feedback & { code: string }>('/settings/test', { method: 'POST', body });
        if (provider === 'codex') onSettings({ ...settings, codex_available: result.code !== 'missing_cli' });
        setFeedback(result);
      } else {
        const result = action === 'save'
          ? await api<Settings>('/settings', { method: 'PATCH', body })
          : await api<Settings>('/settings/connect', { method: 'POST', body });
        onSettings(result);
        setProvider(result.model_provider);
        setFeedback({ ok: true, message: action === 'save' ? 'Settings saved' : `${providers[provider!]} connected.` });
      }
    } catch (err) {
      popup?.close();
      setFeedback({ ok: false, message: (err as Error).message });
    } finally {
      setBusy(undefined);
    }
  }

  function dollars(name: Amount, label: string) {
    const value = switching && name.endsWith('_rate') && !locked(name) ? null : settings[name];
    return <label>{label} (USD)
      <input type="number" name={name} step="any" min="0.000001" disabled={locked(name)}
        required={value != null} defaultValue={value ?? ''} placeholder="Use default" />
    </label>;
  }

  const keys = <>
    {setup ? <h1>Connect an AI provider</h1> : <h2>Connect an AI provider</h2>}
    {!hasProvider(settings) && settings.live_enabled && <p>Anthropic can prepare applications and draft answers in Review. Preparation averaged about 1¢ per application in nine examples. Costs vary.</p>}
    <ApiKeys settings={settings} provider={provider} setup={setup} disabled={!!busy || !!signIn} submit={saveKey} />
  </>;

  if (setup) return <section className="settings-panel">{keys}</section>;

  return <section id="models" className="settings-panel">
    {keys}
    <h2>Models &amp; spending</h2>
    {settings.model_provider && (switching || hasProvider(settings)) && <strong>Active provider · {providers[settings.model_provider]}</strong>}
    {settings.anthropic_console_connected && <strong className="connected">Claude Console connected</strong>}
    {!accounts && <CliStatus key={settings.model_provider} />}
    {settings.locked.length > 0 && <p>Disabled fields are managed by your environment.</p>}
    <form onSubmit={submit} onChange={() => setFeedback(undefined)}><fieldset className="settings-fields" disabled={!!busy}>
      <fieldset className="provider" disabled={locked('model_provider')}>
        <legend>Model provider</legend>
        {(Object.keys(providers) as (keyof typeof providers)[]).filter(value =>
          !accounts || value in dashboards).map(value => (
          <label key={value}>
            <input type="radio" name="model_provider" required value={value}
              checked={provider === value} onChange={() => { setProvider(value); setSignIn(undefined); }} />
            {providers[value]}
          </label>
        ))}
      </fieldset>
      {!provider && <p>Choose a provider to draft answers.</p>}
      {provider === 'codex' && <>
        <p>{settings.codex_available ? 'Codex CLI detected.' : 'Codex CLI not found.'}</p>
        {!settings.codex_available && <p><a href="https://learn.chatgpt.com/docs/cli" target="_blank" rel="noreferrer">Install Codex</a> with <code>npm install -g @openai/codex</code> on this machine.</p>}
        <p>Connect to reuse your existing ChatGPT sign-in or open it in your browser.</p>
        <details>
          <summary>Sign in from a terminal</summary>
          <p>Run <code>codex login --device-auth</code> on this machine, complete the browser steps, then return here.</p>
        </details>
      </>}
      {provider === 'claude' && <p><a href="https://code.claude.com/docs/en/quickstart" target="_blank" rel="noreferrer">Open the Claude Code setup guide</a>. On this machine, run <code>claude auth login</code> and sign in to Claude Code, then return here.</p>}
      {apiProvider === 'anthropic' && !accounts && <>
        {settings.anthropic_console_available ? <div className="settings-actions">
          <button type="submit" value="console" formNoValidate disabled={settings.read_only || locked('model_provider') || !!signIn}>
            {consoleConnected ? 'Reconnect Claude Console' : 'Sign in to Claude Console'}
          </button>
        </div> : <details>
          <summary>Sign in to Claude Console in your browser</summary>
          <p><a href="https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart" target="_blank" rel="noreferrer">Install the Anthropic CLI</a> on this machine, then reload Settings.</p>
        </details>}
      </>}
      {apiProvider && !saved && !consoleConnected
        ? <p>Add your {providers[apiProvider]} key above to connect.</p>
        : <div className="settings-actions">
          {!activeConnection && <button type="submit" value="connect" formNoValidate disabled={!provider || settings.read_only || !!signIn}>
            {busy === 'connect' ? 'Connecting…' : apiProvider ? `Use ${providers[apiProvider]}` : `Connect ${provider ? providers[provider] : 'AI'}`}
          </button>}
          {(!apiProvider || activeConnection) && <button type="submit" value="test" formNoValidate>{busy === 'test' ? 'Testing…' : 'Test connection'}</button>}
        </div>}
      {signIn && <p role="status">Complete sign-in in your browser. <a href={signIn.url} target="_blank" rel="noreferrer">
        Continue to {signIn.provider === 'codex' ? 'ChatGPT' : 'Claude Console'}</a></p>}
      <details>
        <summary>Models and spending limits</summary>
        {provider === 'codex' && <>
          <label>Codex model
            <input name="codex_model" defaultValue={settings.codex_model} disabled={locked('codex_model')}
              required maxLength={128} pattern="[a-zA-Z0-9][a-zA-Z0-9._\-]*" autoComplete="off" spellCheck={false} />
          </label>
          <p>Enter a model ID available on your ChatGPT plan. Form filling uses low reasoning effort.</p>
        </>}
        <p>{apiProvider === 'anthropic' ? settings.model : apiProvider ? settings[`${apiProvider}_model`] : 'Your CLI uses your account limits.'}</p>
        <div className="settings-fields">
          <label>Review answer provider
            <select name="answer_provider" disabled={locked('answer_provider')} value={answerProvider}
              onChange={e => setAnswerProvider(e.target.value === 'meta' ? 'meta' : 'anthropic')}>
              <option value="anthropic">Claude Haiku 5.5</option>
              <option value="meta">Meta Muse Ember 1.1</option>
            </select>
          </label>
          <p>Review sends your profile, saved facts, résumé, interview answers and form questions to this provider. Saved facts can include your birth date.</p>
          {answerProvider === 'meta' ?
            <label>Reasoning effort
              <select name="answer_effort" disabled={locked('answer_effort')} defaultValue={settings.answer_effort ?? 'low'}>
                <option value="low">Low</option>
                <option value="medium">Medium</option>
              </select>
            </label>
          : <p>{settings.anthropic_key_set ? 'Uses your saved Anthropic API key.' :
            'Save an Anthropic API key above to enable Haiku for Review.'}</p>}
        </div>
        <p>The app uses $1 per run and $10 total by default for API providers.</p>
        <div className="settings-pair">
          {dollars('run_cap_usd', 'Per run')}
          {dollars('total_cap_usd', 'Total')}
        </div>
        {apiProvider && <details key={provider}>
          <summary>{providers[apiProvider]} rates per million tokens</summary>
          <div className="settings-pair">
            {dollars('input_rate', 'Input')}
            {dollars('output_rate', 'Output')}
          </div>
        </details>}
        <div className="settings-actions">
          <button type="submit" value="save" disabled={settings.read_only}>{busy === 'save' ? 'Saving…' : 'Save settings'}</button>
        </div>
      </details>
      <p>{settings.live_enabled
        ? 'Your provider can read your résumé and interview answers to prepare your profile and draft applications.'
        : 'Your environment has disabled provider calls.'}</p>
      {feedback && <p role={feedback.ok ? 'status' : 'alert'}>{feedback.message}</p>}
    </fieldset></form>
  </section>;
}

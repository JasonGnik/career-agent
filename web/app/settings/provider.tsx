import { useEffect, useState, type FormEvent } from 'react';
import { api } from '../api';

const accounts = !!process.env.NEXT_PUBLIC_CAREER_ACCOUNTS;
const providers = { anthropic: 'Anthropic', openai: 'OpenAI', codex: 'Codex CLI', claude: 'Claude Code CLI' };

export type Settings = {
  model: string;
  codex_available: boolean;
  model_provider: keyof typeof providers | null;
  openai_model: string;
  gemini_key_set?: boolean;
  openai_key_set: boolean;
  anthropic_key_set: boolean;
  tavily_key_set: boolean;
  run_cap_usd: number | null;
  total_cap_usd: number | null;
  input_rate: number | null;
  output_rate: number | null;
  locked: string[];
  read_only: boolean;
  live_enabled: boolean;
  submit_enabled: boolean;
  gmail_connected: boolean;
  gmail_configured: boolean;
  gmail_provider: 'direct' | 'composio';
  composio_configured: boolean;
};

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
  if (!codes) return null;
  return <p>{(['codex', 'claude'] as const).map(name =>
    <span key={name} style={{display:'block'}}>{providers[name]} · {
      codes[name] === 'ok' ? 'Signed in' : codes[name] === 'missing_cli' ? 'Not installed' :
      codes[name] === 'unauthenticated_cli' ? 'Sign in required' : 'Check connection'
    }</span>)}</p>;
}

type Amount = 'run_cap_usd' | 'total_cap_usd' | 'input_rate' | 'output_rate';
type Feedback = { ok: boolean; message: string };

export function ProviderForm({ settings, onSettings }: { settings: Settings; onSettings: (result: Settings) => void }) {
  const [provider, setProvider] = useState(settings.model_provider);
  const [live, setLive] = useState(settings.live_enabled);
  const [busy, setBusy] = useState<'test' | 'save'>();
  const [confirm, setConfirm] = useState(false);
  const [feedback, setFeedback] = useState<Feedback>();
  const locked = (name: string) => settings.locked.includes(name);

  function resetFeedback() {
    setFeedback(undefined);
    setConfirm(false);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const test = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') === 'test';
    const enable = live && !settings.live_enabled;
    if (!test && enable && !confirm) {
      setConfirm(true);
      return;
    }

    const changes: Record<string, string | number | boolean> = {};
    for (const [key, value] of new FormData(form)) {
      if (typeof value !== 'string' || !value.trim()) continue;
      if (test && key !== 'model_provider' && key !== 'anthropic_api_key' && key !== 'openai_api_key') continue;
      changes[key] = key.endsWith('_usd') || key.endsWith('_rate') ? Number(value) : value.trim();
    }
    if (!test && live !== settings.live_enabled) {
      changes.live_enabled = live;
      if (enable) changes.confirm_live = true;
    }

    setBusy(test ? 'test' : 'save');
    resetFeedback();
    try {
      const body = JSON.stringify(changes);
      if (test) {
        const result = await api<Feedback & { code: string }>('/settings/test', { method: 'POST', body });
        if (provider === 'codex') onSettings({ ...settings, codex_available: result.code !== 'missing_cli' });
        setFeedback(result);
      } else {
        const result = await api<Settings>('/settings', { method: 'PATCH', body });
        form.querySelectorAll<HTMLInputElement>('input[type=password]').forEach(input => { input.value = ''; });
        onSettings(result);
        setProvider(result.model_provider);
        setLive(result.live_enabled);
        setFeedback({ ok: true, message: 'Settings saved' });
      }
    } catch (err) {
      setFeedback({ ok: false, message: (err as Error).message });
    } finally {
      setBusy(undefined);
    }
  }

  function dollars(name: Amount, label: string) {
    return <label>{label} (USD)
      <input type="number" name={name} step="any" min="0.000001" disabled={locked(name)}
        required={settings[name] != null} defaultValue={settings[name] ?? ''} placeholder="Not set" />
    </label>;
  }

  return <form className="settings-panel" onSubmit={submit} onChange={resetFeedback}>
    <h2>Model and search</h2>
    {settings.model_provider && <strong>Active provider · {providers[settings.model_provider]}</strong>}
    {!accounts && <CliStatus key={settings.model_provider} />}
    {settings.locked.length > 0 && <p>Disabled fields are managed by your environment.</p>}
    <fieldset className="settings-fields" disabled={!!busy}>
      <fieldset className="provider" disabled={locked('model_provider')}>
        <legend>Model provider</legend>
        {(Object.keys(providers) as (keyof typeof providers)[]).filter(value =>
          !accounts || value === 'anthropic' || value === 'openai').map(value => (
          <label key={value}>
            <input type="radio" name="model_provider" required value={value}
              checked={provider === value} onChange={() => setProvider(value)} />
            {providers[value]}
          </label>
        ))}
      </fieldset>
      {!provider && <p>Unsupported provider</p>}
      <p>
        {!accounts && (settings.codex_available ? 'Codex CLI detected.' : 'Codex CLI not found.')}{' '}
        {provider === 'codex' ? <>
          {!settings.codex_available && <>Install with <code>npm install -g @openai/codex</code>. </>}
          If needed, sign in with <code>codex login --device-auth</code>.
        </> : provider === 'claude' ? <>Sign in with <code>claude auth login</code> using a Claude subscription.</>
          : provider === 'openai' ? <>OpenAI model · <code>{settings.openai_model}</code></>
          : <>Anthropic model · <code>{settings.model}</code></>}
      </p>
      <div className="settings-pair">
        {provider === 'anthropic' && <label>Anthropic API key
          <input name="anthropic_api_key" type="password" autoComplete="new-password" disabled={locked('anthropic_api_key')}
            placeholder={settings.anthropic_key_set ? 'Set' : 'Not set'} />
        </label>}
        {provider === 'openai' && <label>OpenAI API key
          <input name="openai_api_key" type="password" autoComplete="new-password" disabled={locked('openai_api_key')}
            placeholder={settings.openai_key_set ? 'Set' : 'Not set'} />
        </label>}
        <label>Tavily API key · Optional
          <input name="tavily_api_key" type="password" autoComplete="new-password" disabled={locked('tavily_api_key')}
            placeholder={settings.tavily_key_set ? 'Set' : 'Not set'} />
        </label>
      </div>
      <label>Gemini API key · Interview only
        <input name="gemini_api_key" type="password" autoComplete="new-password" disabled={locked('gemini_api_key')}
          placeholder={settings.gemini_key_set ? 'Set' : 'Not set'} />
      </label>
      <p>Keys are stored locally. Leave blank to keep a saved key. Tavily adds Greenhouse and Ashby search.</p>
      <h2>Spending limits</h2>
      <div className="settings-pair">
        {dollars('run_cap_usd', 'Per run')}
        {dollars('total_cap_usd', 'Total')}
      </div>
      {provider === 'anthropic' || provider === 'openai' ? <details>
        <summary>{providers[provider]} rates per million tokens</summary>
        <p>Check the shared rates when changing API providers or models.</p>
        <div className="settings-pair">
          {dollars('input_rate', 'Input')}
          {dollars('output_rate', 'Output')}
        </div>
      </details> : <p>These limits cover paid search. The selected CLI uses your account and its own limits.</p>}
      <label className="live-mode">
        <input type="checkbox" role="switch" checked={live} disabled={locked('live_enabled')}
          onChange={event => setLive(event.target.checked)} />
        Live mode
      </label>
      <p>{live !== settings.live_enabled
        ? (live ? 'Save to enable live calls.' : 'Save to pause live calls.')
        : (live ? 'Live calls are enabled.' : 'Live calls are paused.')}
        {' '}Live mode lets the model process your résumé and draft answers. It does not enable submission.</p>
      {confirm && <p role="alert">Enable live mode for {provider && providers[provider]}? Your profile and application details may be sent to the provider. Interview calls and résumé extraction are billed separately outside these limits.</p>}
      <div className="settings-actions">
        <button type="submit" disabled={settings.read_only}>
          {busy === 'save' ? 'Saving…' : confirm ? 'Confirm and save' : 'Save settings'}
        </button>
        {confirm ? <button type="button" onClick={resetFeedback}>Cancel</button>
          : <button type="submit" value="test" formNoValidate>{busy === 'test' ? 'Testing…' : 'Test connection'}</button>}
      </div>
      {feedback && <p role={feedback.ok ? 'status' : 'alert'}>{feedback.message}</p>}
    </fieldset>
  </form>;
}

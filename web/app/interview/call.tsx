import { useEffect, useRef, useState, type FormEvent } from 'react';
import { ArrowRight, Check, FileText, Mic, MicOff, Phone, PhoneOff, Upload } from 'lucide-react';
import { api } from '../api';
import { displayValue, type Intake } from './intake-fields';
import { startCall } from './live';

const models = { gemini: 'Gemini 4 Live', openai: 'OpenAI Realtime' };
type Provider = keyof typeof models;
type Availability = Record<Provider, boolean> & { live_enabled?: boolean };
type Connection = Awaited<ReturnType<typeof startCall>>;
type Call =
  | { phase: 'setup' | 'uploading' | 'saving-key' }
  | { phase: 'connecting' | 'ending' }
  | { phase: 'connected'; connection: Connection; muted: boolean; started: number };

function Timer({ started }: { started: number }) {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const tick = setInterval(() => setSeconds(Math.floor((Date.now() - started) / 1000)), 1000);
    return () => clearInterval(tick);
  }, [started]);
  return <span>{[Math.floor(seconds / 60), seconds % 60].map(n => String(n).padStart(2, '0')).join(':')}</span>;
}

function Wave({ active }: { active: boolean }) {
  return <svg className="call-wave" viewBox="0 0 600 126" aria-hidden="true" data-active={active}>
    {Array.from({ length: 29 }, (_, line) => {
      const y = line / 28;
      return <path key={line} style={{ animationDelay: -y * 2 + 's' }} d={
        'M0 63 C123 63 132 ' + (100 - y * 66) + ' 190 63 S264 ' + (186 * y - 32) +
        ' 304 63 S372 ' + (151 - 149 * y) + ' 414 63 S490 63 600 63'
      } />;
    })}
  </svg>;
}

function LinkForm({ connection }: { connection: Connection }) {
  const [url, setUrl] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [field, setField] = useState('linkedin_url');

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      const link = new URL(/^https?:\/\//i.test(url) ? url : 'https://' + url);
      if (!link.hostname.includes('.') || link.username || link.password) throw new Error();
      await connection.paste(field, link.href);
      setUrl('');
    } catch {
      setError('Check the link or try again on the review page.');
    } finally {
      setBusy(false);
    }
  }

  return <form className="call-link" onSubmit={submit}>
    <select aria-label="Link type" value={field} disabled={busy} onChange={e => setField(e.target.value)}>
      <option value="linkedin_url">LinkedIn</option>
      <option value="github_url">GitHub</option>
      <option value="website">Website</option>
      <option value="portfolio_url">Portfolio</option>
    </select>
    <input aria-label="Paste link" placeholder="Paste a link" value={url} disabled={busy} onChange={e => {
      const value = e.target.value.trim();
      setUrl(value);
      if (/^(https?:\/\/)?(www\.)?github\.com\//i.test(value)) setField('github_url');
      else if (/^(https?:\/\/)?(www\.)?linkedin\.com\//i.test(value)) setField('linkedin_url');
      else if (value && field !== 'portfolio_url') setField('website');
    }} />
    <button disabled={!url || busy}>Save link</button>
    {error && <small role="alert">{error}</small>}
  </form>;
}

const preference = 'career-voice-provider';

export function InterviewCall({ data, update }: { data: Intake; update: (data: Intake) => void }) {
  const [provider, setProvider] = useState<Provider>('gemini');
  const [access, setAccess] = useState<Availability>();
  const [call, setCall] = useState<Call>({ phase: 'setup' });
  const [status, setStatus] = useState('');
  const [caption, setCaption] = useState<{ speaker: 'user' | 'agent'; text: string }>();
  const [error, setError] = useState('');
  const [paused, setPaused] = useState(false);
  const current = useRef<AbortController | null>(null);
  const transcript = useRef<HTMLParagraphElement>(null);
  const offline = access?.live_enabled === false;
  const ready = !offline && access?.[provider];
  const name = data.resume_name;
  const returning = paused || !!data.edited?.length || !!data.manual.length;
  const count = Object.keys(data.values).filter(id => !data.fields[id]?.reason).length;
  const saved = count + (count === 1 ? ' detail saved' : ' details saved');
  const changed = data.changed?.filter(id => data.fields[id] && id in data.values) ?? [];

  useEffect(() => {
    const controller = new AbortController();
    api<Availability>('/profile/voice', { signal: controller.signal }).then(keys => {
      if (keys.openai !== keys.gemini) setProvider(keys.openai ? 'openai' : 'gemini');
      else {
        try {
          if (localStorage.getItem(preference) === 'openai') setProvider('openai');
        } catch {}
      }
      setAccess(keys);
    }).catch(reason => {
      if (!controller.signal.aborted) setError(reason.message);
    });
    function leave() {
      current.current?.abort();
      current.current = null;
    }
    window.addEventListener('pagehide', leave);
    return () => {
      window.removeEventListener('pagehide', leave);
      controller.abort();
      leave();
    };
  }, []);

  useEffect(() => {
    const node = transcript.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [caption]);

  async function saveKey(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const key = String(new FormData(form).get('key')).trim();
    if (!key) return setError('Enter an API key for the call.');
    setCall({ phase: 'saving-key' });
    setError('');
    try {
      const body = JSON.stringify({ [provider + '_api_key']: key });
      await api('/settings', { method: 'PATCH', body });
      form.reset();
      setAccess(await api<Availability>('/profile/voice'));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save the key. Try again.');
    } finally {
      setCall({ phase: 'setup' });
    }
  }

  async function upload(file: File) {
    if (!file.size || file.size > 5_000_000) return setError('Choose a nonempty résumé up to 5 MB.');
    setCall({ phase: 'uploading' });
    setError('');
    const body = new FormData();
    body.append('file', file);
    try {
      update(await api<Intake>('/profile/voice/resume?provider=' + (ready ? provider : 'local'), { method: 'POST', body }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not read your résumé. Try again.');
    } finally {
      setCall({ phase: 'setup' });
    }
  }

  async function connect() {
    if (current.current) return;
    const session = new AbortController();
    current.current = session;
    const { signal } = session;
    setCall({ phase: 'connecting' });
    setCaption(undefined);
    setError('');
    setStatus('Connecting…');
    function fail(message: string) {
      if (signal.aborted) return;
      session.abort();
      current.current = null;
      setCall({ phase: 'setup' });
      setError(message);
    }
    try {
      const connection = await startCall(provider, {
        status: message => { if (!signal.aborted) setStatus(message); },
        caption: (speaker, text) => { if (!signal.aborted) setCaption({ speaker, text }); },
        draft: next => { if (!signal.aborted) update(next); },
        error: fail,
      }, signal);
      if (!signal.aborted) {
        setCall({ phase: 'connected', connection, muted: false, started: Date.now() });
        setPaused(true);
      }
    } catch (reason) {
      fail(reason instanceof Error ? reason.message : 'Could not start your call. Try again.');
    }
  }

  async function end(review: boolean) {
    const session = current.current;
    if (!session) return;
    setCall({ phase: 'ending' });
    try {
      if (call.phase === 'connected') await call.connection.stop();
      if (!session.signal.aborted && review) location.hash = 'review';
    } catch {
      setError('The last answer may not have saved. Check your draft before continuing.');
    } finally {
      session.abort();
      current.current = null;
      setCall({ phase: 'setup' });
    }
  }

  if (call.phase === 'setup' || call.phase === 'uploading' || call.phase === 'saving-key') {
    const uploading = call.phase === 'uploading';
    const busy = call.phase !== 'setup';
    const imported = data.resume_fields?.length ?? 0;
    return <section className="call">
      <Wave active={busy} />
      <div className="call-label">Career interview · About 6 minutes</div>
      <h1>{data.confirmed ? 'Update your profile' : returning ? 'Let’s pick up here.' : 'What roles are you going after?'}</h1>
      <p className="call-lede" aria-live="polite">
        {returning || data.confirmed ? saved + '. We can pick up where you left off or change anything that’s out of date.'
          : imported ? 'I found ' + imported + (imported === 1 ? ' detail' : ' details') +
            ' in your résumé. Answer the rest by voice or type your answers on the review page.'
          : name ? 'Your résumé is attached. Continue by voice or type your answers on the review page.'
          : 'Upload your résumé to start a draft. Talk through the details or type your answers, then review your profile before applying.'}
      </p>
      <div className="call-setup">
        <label className="call-upload">
          {name ? <Check size={22} /> : <FileText size={22} />}
          <span>{uploading ? 'Reading your résumé…' : name || 'Upload résumé'}
            <small>{name ? 'Résumé saved' : 'PDF, DOCX, TXT or Markdown · Up to 5 MB'}</small>
          </span>
          {name && !uploading ? 'Replace' : <Upload size={19} />}
          <input type="file" aria-label="Resume file" accept=".pdf,.docx,.txt,.md,.markdown" disabled={busy}
            onChange={event => {
              const file = event.target.files?.[0];
              event.target.value = '';
              if (file) void upload(file);
            }} />
        </label>
        <label className="call-provider">Voice model
          <select aria-label="Voice model" value={provider} disabled={busy || !access || offline} onChange={event => {
            const next = event.target.value as Provider;
            setProvider(next);
            setError('');
            try { localStorage.setItem(preference, next); } catch {}
          }}>
            <option value="gemini">{models.gemini}</option>
            <option value="openai">{models.openai}</option>
          </select>
        </label>
        {offline ? <p className="call-config">
          Voice calls are disabled on this server. You can still upload your résumé and answer manually.
        </p> : access && !ready && <form key={provider} className="call-key" onSubmit={saveKey}>
          <label>{provider === 'gemini' ? 'Gemini' : 'OpenAI'} API key
            <input name="key" type="password" autoComplete="new-password" placeholder="Paste your key to enable the call"
              disabled={busy} required />
          </label>
          <button disabled={busy}>{call.phase === 'saving-key' ? 'Saving…' : 'Save key'}</button>
        </form>}
        {error && <p role="alert">{error} {!access && <button onClick={() => location.reload()}>Try again</button>}</p>}
        <div className="call-actions">
          <button className="primary-button" disabled={!ready || busy} onClick={connect}>
            <Phone size={18} /> {returning ? 'Resume call' : 'Start call'}
          </button>
          {!uploading && <a href="#review">Skip the call, answer manually <ArrowRight size={15} /></a>}
        </div>
        <small>{ready
          ? models[provider] + ' receives your résumé, audio and profile. Your provider bills your key directly, outside search limits.'
          : 'Without a voice key, your résumé stays in this workspace. Manual answers are free.'}</small>
      </div>
    </section>;
  }

  const connected = call.phase === 'connected';
  return <section className="call in-progress" aria-label="Interview call">
    <div className="call-label">{models[provider]} {connected && <> · <Timer started={call.started} /></>}</div>
    <Wave active={connected && (!call.muted || status === 'Speaking')} />
    <h1 role="status">{call.phase === 'ending' ? 'Saving your draft…' : connected && call.muted ? 'Mic muted' : status}</h1>
    <div className="call-caption" aria-live="polite">
      {caption && <><small>{caption.speaker === 'agent' ? 'Career Agent' : 'You'}</small>
        <p ref={transcript}>{caption.text}</p></>}
    </div>
    <div className="call-actions">
      {connected && <button aria-pressed={call.muted} onClick={() => {
        call.connection.mute(!call.muted);
        setCall({ ...call, muted: !call.muted });
      }}>{call.muted ? <MicOff size={18} /> : <Mic size={18} />} {call.muted ? 'Unmute' : 'Mute'}</button>}
      <button disabled={call.phase === 'ending'} onClick={() => end(false)}>
        <PhoneOff size={18} /> {connected ? 'Pause call' : 'Cancel'}
      </button>
      {connected && <button className="primary-button" onClick={() => end(true)}>End &amp; review <ArrowRight size={16} /></button>}
    </div>
    {connected && <LinkForm connection={call.connection} />}
    <div className="call-summary">
      <p aria-live="polite">{data.call_complete ? 'Ready to review' : saved}
        {!!data.manual.length && ' · ' + data.manual.length + ' for manual review'}</p>
      {!!changed.length && <small>{changed.slice(0, 3).map(id => data.fields[id].label + ' · ' + displayValue(data, id)).join('  /  ')}</small>}
      {!data.call_complete && <small>Pause to disconnect. You can pick up the call later.</small>}
    </div>
  </section>;
}

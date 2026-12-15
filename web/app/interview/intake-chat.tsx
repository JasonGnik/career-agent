import { ArrowRight, ArrowUp, Check, ChevronDown, Paperclip, Pencil, Plus } from 'lucide-react';
import { useRouter } from 'next/navigation';
import { Fragment, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { CommandBar } from '../shell';
import { useDictation } from './dictate';
import { displayValue, FieldEditor, type Intake } from './intake-fields';
import './intake.css';

const endpoint = '/profile/intake';
type Turn = { prompt: string; message: string; changes: string[]; feedback: string };
type Entry = { text: string; focus?: string } | { edits: Record<string, unknown> } | { confirm: true };

function byGroup(data: Intake, keys: string[]) {
  const groups = new Map<string, string[]>();
  for (const id of keys) {
    const group = data.fields[id].group;
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group)!.push(id);
  }
  return [...groups];
}

function Profile({ data, edit, busy }: { data: Intake; edit: (key: string) => void; busy: boolean }) {
  const { fields, values, missing, issues, optional } = data;
  const menu = useRef<HTMLDetailsElement>(null);
  const keys = Object.keys(fields);
  const pending = new Set([...missing, ...Object.keys(issues)]);
  const total = keys.length - optional.length;
  return <details className="intake-profile" ref={menu}>
    <summary>
      <span>Review profile</span>
      <progress max={total} value={total - pending.size} aria-label="Profile completion" />
      {pending.size ? pending.size + ' left' : <Check aria-label="Complete" size={16} />}
      <ChevronDown size={15} />
    </summary>
    <div>
      {byGroup(data, keys).map(([group, ids]) => {
        const count = ids.filter(key => pending.has(key)).length;
        return <details key={group}>
          <summary><ChevronDown size={15} />{group}
            {count ? <span>{count} left</span> : ids.every(id => id in values) && <Check aria-label="Complete" size={16} />}
          </summary>
          {ids.map(id => <button key={id} type="button" disabled={busy} onClick={() => {
            menu.current!.open = false;
            edit(id);
          }}>
            {fields[id].label}
            <strong>{issues[id] ? 'Check answer' : optional.includes(id) ? 'Optional' : displayValue(data, id)}</strong>
            {fields[id].reason && <small>Default · {fields[id].reason}</small>}
          </button>)}
        </details>;
      })}
    </div>
  </details>;
}

const prompts: Record<string, string> = {
  legal_name: 'What’s your full legal name?',
  email: 'Which email should employers use?',
  phone: 'What’s your phone number, including the area code?',
  city: 'Where do you live now?',
  experience_summary: 'What work or projects would you like employers to know about?',
  'families.wanted': 'Which roles would you like to find?',
  'levels.keep': 'What seniority levels would you accept?',
  employment_types: 'Would you take full-time, part-time or contract work?',
  'years.experience': 'How many years of relevant experience do you have?',
  'years.stretch': 'How many extra years could a job ask for before you’d rule it out?',
  'degree.held': 'What’s the highest degree you’ve completed, if any?',
  'locations.tiers': 'Where would you work? List your favorite places first.',
  work_modes: 'Are you open to remote, hybrid or on-site jobs?',
  'pay.minimum_annual_usd': 'What annual pay should I use as your private search minimum in US dollars?',
  'travel.cut_above': 'What’s the most travel you’d accept as a percentage?',
  'travel.rank_lower_above': 'How much travel would you prefer?',
  'work_authorization.status': 'What’s your US work status?',
  'work_authorization.needs_sponsorship': 'Will you need visa sponsorship now or in the future?',
  'clearance.held': 'What active clearance do you hold, if any?',
  'clearance.will_obtain': 'Would you get clearance if a job requires it?',
  start_date: 'When could you start?',
  picks: 'How many jobs would you like to review each day or week?',
  period: 'Is that per day or per week?',
};

function question(data: Intake, keys: string[]) {
  const [id] = keys;
  const field = data.fields[id];
  if (data.issues[id]) return field.label + ' · ' + data.issues[id];
  if (id.startsWith('form_')) return field.label + ' ' + field.description;
  if (id.startsWith('eeo_')) return 'What should I put for ' + field.label.toLowerCase() + '? You can say “prefer not to say” or skip.';
  if (keys.length === 1 || id === 'picks') return prompts[id] ?? field.description;
  if (['About you', 'Address', 'Links'].includes(field.group)) {
    const labels = new Intl.ListFormat('en-US').format(keys.map(key => data.fields[key].label.toLowerCase()));
    return 'Could you share your ' + labels + '?';
  }
  return keys.map(key => prompts[key] ?? data.fields[key].description).join(' ');
}

export function IntakeChat() {
  const router = useRouter();
  const [data, setData] = useState<Intake>();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [editing, setEditing] = useState<string>();
  const [extra, setExtra] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [answer, setAnswer] = useState('');
  const [handsFree, setHandsFree] = useState(false);
  const listenNext = useRef(false);
  const chat = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError('');
    try { await action(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Please try again.'); }
    finally { setBusy(false); }
  }
  useEffect(() => {
    const controller = new AbortController();
    api<Intake>(endpoint, { signal: controller.signal }).then(setData).catch(reason => {
      if (!controller.signal.aborted) setError(reason.message);
    });
    return () => controller.abort();
  }, []);
  useEffect(() => {
    if (chat.current) chat.current.scrollTop = chat.current.scrollHeight;
  }, [editing, turns, extra, error]);

  const pending = [...new Set([...Object.keys(data?.issues ?? {}), ...data?.missing ?? []])];
  const ready = !pending.length;
  const optional = extra.filter(id => data?.optional.includes(id));
  const focus = editing ?? pending[0] ?? optional[0];
  const group = data?.fields[focus]?.group;
  const first = !turns.length && focus === 'legal_name' && !editing;
  const queue = ready ? optional : pending;
  const nextGroup = queue.findIndex(id => data?.fields[id]?.group !== group);
  const limit = data?.issues[focus] || focus?.startsWith('form_') || focus?.startsWith('eeo_') ? 1 : 3;
  const questions = queue.slice(0, nextGroup === -1 ? limit : Math.min(limit, nextGroup));
  const prompt = !data ? '' : editing ? 'Edit ' + data.fields[editing].label :
    ready && !questions.length ? (data.confirmed ? 'Your profile is ready.' : 'Does this look right?') :
    first && !data.issues[focus] ? 'Tell me about yourself and the job you want. You can include your contact details in the same reply.' :
    question(data, questions);

  function remember(result: Intake, message: string, changes: string[], feedback = '') {
    setData(result);
    setEditing(undefined);
    setExtra(result.optional.filter(id => optional.includes(id) ||
      (optional.length && !data?.fields[id] && result.fields[id].group === group)));
    setTurns(prev => [...prev.map(turn => ({
      ...turn, changes: turn.changes.filter(key => key in result.values && !changes.includes(key)),
    })), { prompt, message, feedback, changes: changes.filter(key => key in result.values) }]);
  }
  function send(entry: Entry, message: string, resumeVoice = false) {
    void run(async () => {
      const result = await api<Intake>(endpoint, { method: 'POST', body: JSON.stringify(entry) });
      if ('confirm' in entry && result.confirmed) {
        router.push('/finder');
        return;
      }
      if ('text' in entry) setAnswer('');
      listenNext.current = resumeVoice;
      const changes = result.changed ?? [];
      const deferred = focus && result.missing.includes(focus) && result.missing[0] !== focus;
      const missed = !changes.length && !Object.keys(result.issues).length;
      const retry = deferred ? 'We can come back to that.' : 'I didn’t catch a new detail. Try naming the field or choose one below.';
      remember(result, message, changes, missed ? retry : '');
    });
  }
  function submit(text: string, resumeVoice = false) {
    if (!text.trim()) return;
    setAnswer(text);
    if (data && ready && !editing) {
      const command = text.trim().toLowerCase().replace(/[.,!?]+$/, '');
      const spoken = (phrase: string) => phrase.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim();
      const topic = data.optional.filter(id => spoken(data.fields[id].group) === spoken(command));
      if (topic.length || (optional.length && ['skip', 'pass', 'back to review'].includes(command))) {
        setExtra(topic.length || command === 'back to review' ? topic : optional.slice(1));
        setAnswer('');
        listenNext.current = resumeVoice;
        setTurns(prev => [...prev, { prompt, message: text, changes: [], feedback: '' }]);
        return;
      }
    }
    if (ready && !editing && /^confirm profile[.,!?]?$/i.test(text.trim())) send({ confirm: true }, text);
    else send({ text: text.trim(), focus }, text, resumeVoice);
  }
  const { mic, recording, toggle } = useDictation(answer, setAnswer, text => submit(text, handsFree));
  useEffect(() => {
    if (!listenNext.current || busy || recording) return;
    listenNext.current = false;
    if (handsFree && !document.hidden) toggle();
  }, [busy, handsFree, recording, toggle]);
  useEffect(() => {
    if (recording && input.current) input.current.scrollTop = input.current.scrollHeight;
  }, [recording, answer]);
  const locked = busy || recording;

  function upload(file: File) {
    void run(async () => {
      if (file.size > 5_000_000) throw new Error('Choose a file up to 5 MB.');
      const body = new FormData();
      body.append('file', file);
      await api('/profile/import/resume', { method: 'POST', body });
      const result = await api<Intake>(endpoint);
      const changes = Object.keys(result.values).filter(id =>
        JSON.stringify(result.values[id]) !== JSON.stringify(data?.values[id]));
      remember(result, file.name, changes, changes.length ? 'I found these details in your résumé.' :
        'I imported your résumé. It didn’t add any new details here.');
    });
  }

  function chip(id: string) {
    if (!data?.fields[id]) return;
    const saved = id in data.values;
    return <button type="button" key={id} disabled={locked} aria-pressed={editing === id}
      onClick={() => setEditing(editing === id ? undefined : id)}>
      {saved ? <Pencil size={13} /> : <Plus size={14} />}
      {saved && id.startsWith('form_') && <small>{data.fields[id].group}</small>}
      {data.fields[id].label}{saved && <strong>{displayValue(data, id)}</strong>}
    </button>;
  }

  const defaults = Object.keys(data?.fields ?? {}).filter(id => data?.fields[id].reason);
  return <div className="intake-page">
    <CommandBar current="Interview" />
    <main className="intake" data-career-screen>
      <header>
        <h1>Career interview</h1>
        <a href="#documents">Interview topics</a><a href="#missing">Job questions</a>
        {data && <Profile data={data} busy={locked} edit={setEditing} />}
      </header>
      {!data ? <div>{error ? <>
        <p role="alert">{error}</p><button onClick={() => run(async () => setData(await api<Intake>(endpoint)))}>Try again</button>
      </> : 'Loading your profile…'}</div> :
        <section aria-label="Interview conversation" aria-busy={busy}>
          <div className="intake-thread" role="log" aria-label="Messages" ref={chat}>
            {turns.map((turn, index) => <Fragment key={index}>
              <div className="intake-agent"><p>{turn.prompt}</p></div>
              <p className="intake-reply"><span className="sr-only">You </span><span>{turn.message}</span></p>
              {(turn.feedback || !!turn.changes.length) && <div className="intake-agent">
                {turn.feedback && <p>{turn.feedback}</p>}
                {!!turn.changes.length && <div className="intake-options">{turn.changes.map(chip)}</div>}
              </div>}
            </Fragment>)}
            <div className="intake-agent">
              <div className="intake-byline">Career Agent <span>{group || 'Review'}</span></div>
              {editing ? <FieldEditor key={editing} data={data} id={editing} busy={locked}
                close={() => setEditing(undefined)} save={value =>
                  send({ edits: { [editing]: value } }, data.fields[editing].label + (value == null ? ' reset' : ' updated'))} /> : <>
                <p role={data.issues[focus] ? 'alert' : undefined}>{prompt}</p>
                {!!questions.length && <>
                  {first && <p>Upload your résumé whenever you like. Tap any detail to edit it.</p>}
                  {focus.startsWith('eeo_') && <button className="interview-link" disabled={locked}
                    onClick={() => send({ edits: { [focus]: 'Decline to answer' } }, 'Prefer not to say')}>Prefer not to say</button>}
                  <div className="intake-options">{questions.map(chip)}</div>
                  {ready && <div className="intake-actions">
                    <button className="interview-link" disabled={locked} onClick={() => setExtra(optional.slice(1))}>Skip this question</button>
                    <button className="interview-link" disabled={locked} onClick={() => setExtra([])}>Back to review</button>
                  </div>}
                </>}
                {ready && !questions.length && <>
                  <p>You’ll review {String(data.values.picks)} jobs per {String(data.values.period)}
                    {data.values.period === 'day' && ' (' + Number(data.values.picks) * 7 + ' per week)'} before any dry runs.</p>
                  {data.optional.length > 0 && <>
                    <p>Want to prefill more applications? Say or choose an optional topic. You’ll review consent and attestations on each form.</p>
                    <div className="intake-options">
                      {byGroup(data, data.optional).map(([name, ids]) => <button key={name} type="button" disabled={locked}
                        onClick={() => setExtra(ids)}><Plus size={14} />{name}</button>)}
                    </div>
                  </>}
                  <button className="primary-button" disabled={locked || !!answer.trim()} onClick={() => send({ confirm: true }, '')}>
                    Confirm profile and open Finder <ArrowRight size={16} />
                  </button>
                </>}
              </>}
              {ready && !editing && defaults.length > 0 && <details className="intake-defaults">
                <summary>Review defaults ({defaults.length})</summary>
                {defaults.map(id => <div className="intake-options" key={id}>{chip(id)}<small>{data.fields[id].reason}</small></div>)}
              </details>}
            </div>
            {busy && <small role="status">Checking your details…</small>}
            {error && <p role="alert">{error}</p>}
          </div>
          <form className="intake-compose" onSubmit={event => { event.preventDefault(); submit(answer); }}>
            <textarea ref={input} aria-label="Your answer" value={answer} readOnly={locked} rows={2}
              onChange={e => setAnswer(e.target.value)}
              placeholder={recording ? 'Listening…' : editing ? 'Dictate a correction…' : ready && !questions.length ?
                'Add details, correct anything or say “confirm profile”…' : first ?
                'I want hybrid QA engineer roles in Chicago. I have five years of experience…' :
                questions.length === 1 ? data.fields[focus].label + '…' : 'Type or dictate your reply…'}
              onKeyDown={event => {
                if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing && !locked) {
                  event.preventDefault();
                  submit(answer);
                }
              }} />
            <fieldset className="intake-actions" disabled={busy}>
              <label className="intake-upload" title="Upload résumé">
                <Paperclip size={16} /><span>Upload résumé</span>
                <input type="file" aria-label="Resume file" accept=".pdf,.docx,.txt,.md,.markdown" disabled={locked}
                  onChange={event => {
                    const file = event.target.files?.[0];
                    event.target.value = '';
                    if (file) upload(file);
                  }} />
              </label>
              {mic()}
              <label className="intake-hands-free">
                <input type="checkbox" checked={handsFree} disabled={recording}
                  onChange={event => setHandsFree(event.target.checked)} /> Keep listening between replies
              </label>
              <button type="submit" className="primary-button" disabled={recording || !answer.trim()}>Send answer <ArrowUp size={16} /></button>
            </fieldset>
            <small role="status">{recording ? 'Listening. Say “send answer” or “stop dictation”.' :
              'Say “send answer” to reply. Your browser may send audio to its speech service.'}</small>
          </form>
        </section>}
    </main>
  </div>;
}

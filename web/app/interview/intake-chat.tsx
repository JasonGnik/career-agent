import { ArrowRight, ArrowUp, Check, ChevronDown, FileUp, Pencil, Plus } from 'lucide-react';
import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { CommandBar } from '../shell';
import { useDictation } from './dictate';
import { displayValue, FieldEditor, type Intake } from './intake-fields';
import './intake.css';

const endpoint = '/profile/intake';
const prompts: Record<string, string> = {
  'About you': 'What should I know about you?',
  Roles: 'What kind of job would you say yes to?',
  Experience: 'How should I match your experience?',
  'Location and pay': 'What would make a job work for you?',
  Eligibility: 'Which US work and clearance details apply to you?',
  Applications: 'What should I tell employers?',
  'Review pace': 'How many jobs would you like to review?',
};
const examples: Record<string, string> = {
  'About you': 'My name is Ada Example. I live in Seattle. Experience leading software teams for four years.',
  Roles: 'I want QA engineer roles, full time. Levels entry level and associate.',
  Experience: 'I have five years of experience, a bachelor’s degree. Extra years two.',
  'Location and pay': 'Locations Chicago then Seattle. Work modes hybrid. Minimum pay $90k. Maximum travel 25 percent. Prefer travel up to 10 percent.',
  Eligibility: 'I am a US citizen. No sponsorship. No clearance. Willing to get clearance yes.',
  Applications: 'Start date immediately. Notice period two weeks. Willing to relocate yes.',
  'Review pace': '100 per week',
};
type Turn = { message: string; changes: string[] };
type Entry = { text: string; focus?: string } | { edits: Record<string, unknown> } | { confirm: true };

function Profile({ data, edit, busy }: { data: Intake; edit: (key: string) => void; busy: boolean }) {
  const { fields, values, missing, issues, optional } = data;
  const groups = new Map<string, string[]>();
  for (const [id, { group }] of Object.entries(fields)) {
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group)!.push(id);
  }
  const required = Object.keys(fields).filter(key => !optional.includes(key));
  const done = required.filter(key => !missing.includes(key) && !issues[key]).length;
  return <aside aria-label="Profile progress">
    <div className="intake-line"><h2>Your profile</h2><span>{required.length - done} left</span></div>
    <progress max={required.length} value={done} aria-label="Profile completion" />
    {[...groups].map(([group, keys]) => {
      const count = keys.filter(key => missing.includes(key) || issues[key]).length;
      return <details key={group}>
        <summary><ChevronDown size={15} /> {group}
          {count ? <span>{count} left</span> : <Check aria-label="Complete" size={16} />}
        </summary>
        {keys.map(id => <button key={id} type="button" disabled={busy} onClick={() => edit(id)}>
          {fields[id].label}
          <strong>{issues[id] ? 'Check answer' : optional.includes(id) && !(id in values) ? 'Optional' : displayValue(data, id)}</strong>
          {fields[id].reason && <small>Default · {fields[id].reason}</small>}
        </button>)}
      </details>;
    })}
    <div className="intake-links"><a href="#documents">Interview topics</a><a href="#missing">Job questions</a></div>
  </aside>;
}

export function IntakeChat() {
  const router = useRouter();
  const [data, setData] = useState<Intake>();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [editing, setEditing] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [answer, setAnswer] = useState('');
  const [handsFree, setHandsFree] = useState(false);
  const listenNext = useRef(false);
  const chat = useRef<HTMLElement>(null);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError('');
    try { await action(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Please try again.'); }
    finally { setBusy(false); }
  }
  function load() {
    void run(async () => setData(await api<Intake>(endpoint)));
  }
  useEffect(() => {
    const controller = new AbortController();
    api<Intake>(endpoint, { signal: controller.signal }).then(setData).catch(reason => {
      if (!controller.signal.aborted) setError(reason.message);
    });
    return () => controller.abort();
  }, []);
  useEffect(() => {
    if (editing) chat.current?.querySelector('.intake-editor')?.scrollIntoView({ block: 'nearest' });
    else if (turns.length) chat.current?.querySelector('.intake-byline')?.scrollIntoView({ block: 'nearest' });
  }, [editing, turns]);

  const pending = [...new Set([...Object.keys(data?.issues ?? {}), ...data?.missing ?? []])];
  const focus = editing ?? pending[0];
  const group = data?.fields[focus]?.group ?? '';
  const questions = pending.filter(id => data?.fields[id]?.group === group &&
    !(id === 'display_name' && pending.includes('legal_name')) &&
    !(id === 'summary' && pending.includes('experience_summary')));
  const ready = !pending.length;

  function send(entry: Entry, message: string, resumeVoice = false) {
    void run(async () => {
      const result = await api<Intake>(endpoint, { method: 'POST', body: JSON.stringify(entry) });
      setData(result);
      if ('confirm' in entry && result.confirmed) {
        router.push('/finder');
        return;
      }
      if ('text' in entry) setAnswer('');
      listenNext.current = resumeVoice;
      setEditing(undefined);
      setTurns(prev => [...prev, { message, changes: result.changed ?? [] }]);
    });
  }
  function submit(text: string, resumeVoice = false) {
    if (!text.trim()) return;
    setAnswer(text);
    if (ready && !editing && /^confirm profile[.,!?]?$/i.test(text.trim())) send({ confirm: true }, text);
    else send({ text: text.trim(), focus }, text, resumeVoice);
  }
  const { mic, recording, toggle } = useDictation(answer, setAnswer, text => submit(text, handsFree));
  useEffect(() => {
    if (!listenNext.current || busy || recording) return;
    listenNext.current = false;
    if (handsFree && !document.hidden) toggle();
  }, [busy, handsFree, recording, toggle]);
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
      setData(result);
      setEditing(undefined);
      setTurns(prev => [...prev, { message: 'Imported ' + file.name, changes }]);
    });
  }

  function chip(id: string) {
    if (!data) return;
    const saved = id in data.values;
    return <button type="button" key={id} disabled={locked} aria-pressed={editing === id}
      onClick={() => setEditing(editing === id ? undefined : id)}>
      {saved ? <Pencil size={13} /> : <Plus size={14} />}
      {data.fields[id].label}{saved && <strong>{displayValue(data, id)}</strong>}
    </button>;
  }

  const last = turns.at(-1);
  const first = !last && !data?.values.legal_name;
  const defaults = Object.keys(data?.fields ?? {}).filter(id => data?.fields[id].reason);
  const optional = data?.optional.filter(id => !(id in data.values)) ?? [];
  return <>
    <CommandBar current="Interview" />
    <main className="intake" data-career-screen>
      <header>
        <h1>Career interview</h1>
        <label className="intake-upload"><FileUp size={16} /> Upload résumé
          <input type="file" aria-label="Resume file" accept=".pdf,.docx,.txt,.md,.markdown" disabled={!data || locked}
            onChange={event => {
              const file = event.target.files?.[0];
              event.target.value = '';
              if (file) upload(file);
            }} />
        </label>
      </header>
      {!data ? <div>{error ? <>
        <p role="alert">{error}</p><button onClick={load}>Try again</button>
      </> : 'Loading your profile…'}</div> : <>
        <section ref={chat} aria-label="Interview conversation" aria-busy={busy}>
          {turns.length > 1 && <details>
            <summary>Earlier replies ({turns.length - 1})</summary>
            {turns.slice(0, -1).map(({ message }, i) => <p className="intake-reply" key={i}>{message}</p>)}
          </details>}
          {last && <p className="intake-reply">{last.message}</p>}
          <div aria-live="polite">
            <div className="intake-byline">Career Agent <span>{group || 'Review'}</span></div>
            {last && !!last.changes.length && <>
              <p>I picked up these details. Select any to change it.</p>
              <div className="intake-options">{last.changes.map(chip)}</div>
            </>}
            {last && !last.changes.length &&
              <p>I didn’t find any new details. Try saying a field name and your answer, or choose a field below.</p>}
            {Object.entries(data.issues).map(([key, issue]) =>
              <p key={key} role="alert">{data.fields[key]?.label} · {issue}</p>)}
            {!editing && !ready && <>
              <h2>{prompts[group] ?? 'Can you fill in these details?'}</h2>
              {first && <p>Upload your résumé to skip details it covers, or talk me through your background and ideal job.</p>}
              <div className="intake-options">{questions.map(chip)}</div>
              <p>{group === 'Review pace' ? 'Pick a daily or weekly goal. A daily goal of 10 also sets a weekly goal of 70.' :
                questions.length === 1 ? data.fields[focus]?.description :
                'Say a field name and its answer, or pick a field to see options. You can cover several in one reply.'}</p>
            </>}
            {!editing && ready && <>
              <h2>{data.confirmed ? 'Your profile is ready.' : 'Does this look right?'}</h2>
              <p>Review your profile and defaults. Your goal is {String(data.values.picks)} jobs per {String(data.values.period)}
                {data.values.period === 'day' && ' (' + Number(data.values.picks) * 7 + ' per week)'}. You’ll review matches before a dry run.</p>
              {optional.length > 0 && <>
                <p>Optional answers still open</p>
                <div className="intake-options">{optional.map(chip)}</div>
              </>}
              {data.warnings?.map(warning => <p key={warning}>{warning}</p>)}
              <button className="primary-button" disabled={locked || !!answer.trim()} onClick={() => send({ confirm: true }, '')}>
                Confirm profile and open Finder <ArrowRight size={16} />
              </button>
            </>}
          </div>
          {editing && <FieldEditor key={editing} data={data} id={editing} busy={locked}
            close={() => setEditing(undefined)} save={value => send({ edits: { [editing]: value } }, data.fields[editing].label + ' updated')} />}
          {error && <p role="alert">{error}</p>}
          <form className="intake-compose" onSubmit={event => { event.preventDefault(); submit(answer); }}>
            <textarea aria-label="Your answer" value={answer} readOnly={locked} rows={3}
              onChange={e => setAnswer(e.target.value)}
              placeholder={recording ? 'Listening…' : editing ? 'Dictate a correction…' : ready ? 'Make a correction or say “confirm profile”…' :
                first ? 'I want QA engineer roles in Chicago or Austin, hybrid or remote. I have five years of experience and need at least $90k.' :
                questions.length === 1 && focus !== 'picks' ? data.fields[focus].label + '…' : examples[group] ?? 'Answer as many as you like…'}
              onKeyDown={event => {
                if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing && !locked) {
                  event.preventDefault();
                  submit(answer);
                }
              }} />
            <fieldset className="intake-actions" disabled={busy}>
              {mic()}
              <label className="intake-hands-free">
                <input type="checkbox" checked={handsFree} disabled={recording}
                  onChange={event => setHandsFree(event.target.checked)} /> Keep listening between replies
              </label>
              <button type="submit" className="primary-button" disabled={recording || !answer.trim()}>Send answer <ArrowUp size={16} /></button>
            </fieldset>
          </form>
          <small>{recording ? 'Listening. Say “send answer” or “stop dictation”.' :
            'You can say “send answer” after dictating. Your browser may send audio to its speech service.'}</small>
          {defaults.length > 0 && <details className="intake-defaults">
            <summary>Review defaults ({defaults.length})</summary>
            {defaults.map(id => <div className="intake-options" key={id}>{chip(id)}<small>{data.fields[id].reason}</small></div>)}
          </details>}
        </section>
        <Profile data={data} busy={locked} edit={setEditing} />
      </>}
    </main>
  </>;
}

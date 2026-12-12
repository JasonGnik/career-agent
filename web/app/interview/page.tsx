'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import { ArrowRight, Check, FileUp, Linkedin, X } from 'lucide-react';
import { api } from '../api';
import { TopBar } from '../shell';
import type { InterviewQuestion } from '../types';
import { ProviderForm, useSettings } from '../settings/provider';
import '../settings/settings.css';
import './interview.css';

const steps = [
  { id: 'documents', title: 'Your résumé', heading: 'Start with your résumé', fields: [] },
  { id: 'contact', title: 'Contact details', heading: 'How can employers reach you?', fields: ['legal_name', 'email', 'phone', 'city'] },
  { id: 'search', title: 'Job preferences', heading: 'What should Finder look for?', fields: ['target_roles', 'locations', 'workplace_types', 'salary_floor'] },
  { id: 'eligibility', title: 'Work eligibility', heading: 'When and where can you work?', fields: ['work_authorization', 'sponsorship', 'start_date'] },
  { id: 'automation', title: 'Application controls', heading: 'How hands-off should I be?', fields: ['daily_apply_cap', 'autonomy_level'] },
];
const modes = [
  ['approve_every', 'Approve every job', 'Review each card and choose Yes or No.'],
  ['auto_ready', 'Auto-apply to ready cards', 'Only when there are no open questions.'],
  ['auto_threshold', 'Auto-apply above a threshold', 'Only ready cards that also meet your score threshold.'],
];
type Field = { id: string; question: string; type: string; answer: string; fact_id: string | null };
type Setup = {
  questions: Field[];
  documents: string[];
  policy: { daily_apply_cap: number; autonomy_level: string };
  submit_enabled: boolean;
  timezone: string;
  threshold: number;
};
type Optional = { pending: InterviewQuestion[]; saved: { id: string; label: string; answer: string }[] };

const contacts: Record<string, string> = { legal_name: 'Legal name', email: 'Email', phone: 'Phone', city: 'City' };
const roles = ['Software Engineer', 'Product Manager', 'Data Analyst', 'AI Engineer', 'Solutions Engineer', 'QA Engineer'];
const cities = ['Chicago, IL', 'New York, NY', 'San Francisco Bay Area', 'Seattle, WA', 'Austin, TX'];
const workplaces = ['Remote', 'Hybrid', 'Onsite'];

function items(answer: string) {
  return answer.split(';').map(item => item.trim()).filter(Boolean);
}

function Contact({ id, answer, type }: Field) {
  const [editing, setEditing] = useState(!answer);
  return <div className="contact">
    <label htmlFor={editing ? id : undefined}>{contacts[id]}</label>
    {editing ? <input id={id} name={id} defaultValue={answer} maxLength={4000} autoFocus={!!answer}
      type={type === 'phone' ? 'tel' : type} /> : <>
      <span>{answer}</span>
      <button type="button" aria-label={'Edit ' + contacts[id]} onClick={() => setEditing(true)}>Edit</button>
    </>}
  </div>;
}

function MultiChoice({ field, options, custom }: { field: Field; options: string[]; custom?: string }) {
  const [selected, setSelected] = useState(() => items(field.answer));
  const [draft, setDraft] = useState<string>();
  const available = options.filter(option => !selected.some(value => value.toLowerCase() === option.toLowerCase()));
  const addition = draft?.trim();
  const values = addition && !selected.some(value => value.toLowerCase() === addition.toLowerCase())
    ? [...selected, addition] : selected;
  function add() {
    setSelected(values);
    setDraft(undefined);
  }
  return <fieldset>
    <legend>{field.question}</legend>
    <input type="hidden" name={field.id} value={values.join('; ') || (field.answer ? 'none' : '')} />
    <div className="pills">
      {[...selected, ...available].map(value => {
        const active = selected.includes(value);
        return <button type="button" key={value} aria-pressed={active}
          onClick={() => setSelected(active ? selected.filter(item => item !== value) : [...selected, value])}>
          {value}{active && <X size={14} aria-hidden />}
        </button>;
      })}
      {custom && <button type="button" aria-expanded={draft !== undefined}
        onClick={() => setDraft(draft === undefined ? '' : undefined)}>+ Other {custom}</button>}
    </div>
    {draft !== undefined && <div className="custom">
      <input autoFocus aria-label={'Other ' + custom} maxLength={200} value={draft} onChange={e => setDraft(e.target.value)}
        onKeyDown={e => {
          if (e.key === 'Enter') { e.preventDefault(); add(); }
        }} />
      <button type="button" disabled={!addition} onClick={add}>Add</button>
    </div>}
  </fieldset>;
}

type Preset = [label: string, value: string];

function startDates(): Preset[] {
  const now = new Date();
  const year = now.getFullYear(), month = now.getMonth(), day = now.getDate();
  const date = (offset: number, d: number) => new Date(Date.UTC(year, month + offset, d)).toISOString().slice(0, 10);
  const nextMonthDays = new Date(year, month + 2, 0).getDate();
  return [['Immediately', date(0, day)], ['2 weeks', date(0, day + 14)], ['1 month', date(1, Math.min(day, nextMonthDays))]];
}

function SingleChoice({ field, options }: { field: Field; options: Preset[] }) {
  const { id, question, answer, type } = field;
  const [value, setValue] = useState(answer);
  const [custom, setCustom] = useState(!!answer && !options.some(([, v]) => v === answer));
  return <fieldset>
    <legend>{question}</legend>
    <div className="pills">
      {options.map(([label, v]) => <button type="button" key={v} aria-pressed={!custom && v === value}
        onClick={() => { setCustom(false); setValue(!custom && value === v && !answer ? '' : v); }}>{label}</button>)}
      {type !== 'yes_no' && <button type="button" aria-pressed={custom} onClick={() => setCustom(true)}>Custom</button>}
    </div>
    {custom ? <input className="custom" autoFocus aria-label={question} name={id} value={value} onChange={e => setValue(e.target.value)}
      type={type === 'date' ? 'date' : 'number'} min={type === 'date' ? undefined : 0}
      max={type === 'salary' ? 300000 : undefined} /> : <input type="hidden" name={id} value={value} />}
    {type === 'salary' && <small>Annual USD, for search only.</small>}
  </fieldset>;
}

function Answer({ field }: { field: Field }) {
  const { id, question, type, answer } = field;
  if (id === 'target_roles') return <MultiChoice field={field} options={roles} custom="role" />;
  if (id === 'locations') return <MultiChoice field={field} options={cities} custom="city" />;
  if (id === 'workplace_types') return <MultiChoice field={field} options={workplaces} />;
  if (id === 'salary_floor') return <SingleChoice field={field} options={[60, 80, 100, 120, 150, 200].map(k => ['$' + k + 'k', String(k * 1000)])} />;
  if (id === 'daily_apply_cap') return <SingleChoice field={field} options={['5', '10', '20'].map(n => [n, n])} />;
  if (id === 'start_date') return <SingleChoice field={field} options={startDates()} />;
  if (type === 'yes_no') return <SingleChoice field={field} options={[['Yes', 'yes'], ['No', 'no']]} />;
  if (id === 'autonomy_level') return <fieldset>
    <legend>{question}</legend>
    {modes.map(([value, label, note]) => <label className="mode" key={value}>
      <input type="radio" name={id} value={value} defaultChecked={value === answer} />
      <span>{label}<small>{note}</small></span>
    </label>)}
  </fieldset>;
  return <Contact {...field} />;
}

export default function InterviewPage() {
  const router = useRouter();
  const { settings, setSettings, error: settingsError } = useSettings();
  const [step, setStep] = useState(0);
  const provider = step === -1;
  const [setup, setSetup] = useState<Setup>();
  const [optional, setOptional] = useState<Optional>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const current = steps[step];
  const last = step === steps.length - 1;
  const later = step === steps.length;

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError('');
    setNotice('');
    try { await action(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not save. Try again.'); }
    finally { setBusy(false); }
  }

  async function load() {
    const profile = await api<Setup>('/profile/onboarding');
    const locations = profile.questions.find(q => q.id === 'locations');
    const workplace = profile.questions.find(q => q.id === 'workplace_types');
    if (locations?.answer && workplace) {
      const places = items(locations.answer);
      const cities = places.filter(city => city.toLowerCase() !== 'remote');
      locations.answer = cities.join('; ');
      if (!workplace.fact_id) {
        const remote = cities.length !== places.length;
        workplace.answer = workplaces.filter(mode => mode === 'Remote' ? remote : cities.length > 0).join('; ');
      }
    }
    setSetup(profile);
  }

  useEffect(() => {
    const index = steps.findIndex(item => '#' + item.id === location.hash);
    if (location.hash === '#provider') setStep(-1);
    else if (index >= 0) setStep(index);
    void run(async () => {
      await load();
      if (location.hash === '#later') {
        setStep(steps.length);
        await loadOptional();
      }
    });
  }, []);

  useEffect(() => {
    document.querySelector('.onboarding button[aria-current]')?.scrollIntoView({ inline: 'nearest', block: 'nearest' });
  }, [step]);

  function navigate(index: number) {
    setStep(index);
    setNotice('');
    setError('');
    history.replaceState(null, '', index === -1 ? '#provider' : '#' + (steps[index]?.id ?? 'later'));
    window.scrollTo(0, 0);
    if (index === steps.length) void run(loadOptional);
  }

  async function loadOptional() {
    setOptional(await api<Optional>('/profile/onboarding/optional'));
  }

  function upload(kind: string, file: File) {
    void run(async () => {
      if (file.size > 5_000_000) throw new Error('Choose a file up to 5 MB.');
      const body = new FormData();
      body.append('file', file);
      await api('/profile/import/' + kind, { method: 'POST', body });
      await load();
      setNotice('Imported ' + file.name + '. Review the details in the next steps.');
    });
  }

  const fields = setup?.questions.filter(q => current?.fields.includes(q.id)) ?? [];

  async function save(form: FormData) {
    if (!setup) return;
    if (last) {
      await api('/profile/autonomy', { method: 'PUT', body: JSON.stringify({
        daily_apply_cap: Number(form.get('daily_apply_cap') || setup.policy.daily_apply_cap),
        autonomy_level: form.get('autonomy_level'),
      }) });
      router.push('/apply');
      return;
    }
    try {
      for (const field of fields) {
        const answer = String(form.get(field.id) ?? '').trim();
        const saveLegacyWorkplace = field.id === 'workplace_types' && !field.fact_id && !!field.answer &&
          form.get('locations') !== fields.find(q => q.id === 'locations')?.answer;
        if (!answer || (answer === field.answer && !saveLegacyWorkplace)) continue;
        if (field.fact_id) {
          await api('/profile/facts/' + field.fact_id, { method: 'PATCH', body: JSON.stringify({ answer }) });
        } else {
          await api('/profile/onboarding/answers', { method: 'POST', body: JSON.stringify({ question_id: field.id, answer }) });
        }
      }
    } finally {
      await load();
    }
    navigate(step + 1);
  }

  function saveOptional(id: string, answer: string, edit: boolean) {
    void run(async () => {
      const fact = await api<{ confidence: number }>(edit ? '/profile/facts/' + id : '/profile/interview/answers', {
        method: edit ? 'PATCH' : 'POST', body: JSON.stringify(edit ? { answer } : { question_id: id, answer }),
      });
      await loadOptional();
      setNotice(fact.confidence ? 'Answer saved.' : 'Please clarify your answer using the format in the question.');
    });
  }

  return <>
    <TopBar context={<Link href="/apply">Application review →</Link>} />
    <main className="career-setup">
      <aside className="onboarding">
        <h1>Career setup</h1>
        <nav aria-label="Setup steps">
          <button disabled={busy} aria-current={provider ? 'step' : undefined}
            onClick={() => navigate(-1)}>Model and search</button>
          {steps.map((item, index) => <button key={item.id} disabled={busy}
            aria-current={step === index ? 'step' : undefined} onClick={() => navigate(index)}>
            <span>{index + 1}</span>{item.title}
          </button>)}
          <button disabled={busy} aria-current={later ? 'step' : undefined}
            onClick={() => navigate(steps.length)}>Optional · Later</button>
        </nav>
      </aside>
      {provider ? <section>
        {settings ? <ProviderForm settings={settings} onSettings={setSettings} />
          : <p role={settingsError ? 'alert' : 'status'}>{settingsError || 'Loading settings…'}</p>}
        <button className="resume-setup" onClick={() => navigate(0)}>Back to résumé <ArrowRight size={18} /></button>
      </section> : <section className="onboarding" aria-busy={busy}>
        <p className="step-count">{later ? 'Optional' : 'Step ' + (step + 1) + ' of ' + steps.length}</p>
        <h2>{current?.heading ?? 'Stories and extra details'}</h2>
        {error && <p role="alert">{error}</p>}
        {notice && <p role="status">{notice}</p>}
        {!setup && (error ? <button onClick={() => run(load)}>Try again</button> : 'Loading your profile…')}
        {setup && !later && <form key={step} onSubmit={event => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          void run(() => save(form));
        }}>
          {step === 0 ? <>
            {settings && !settings.live_enabled
              ? <p className="policy-note">Résumé import works offline. To draft answers, <button type="button"
                className="open-provider" disabled={busy} onClick={() => navigate(-1)}>connect a model and enable live mode</button>.</p>
              : <p>We’ll fill in your contact details and work history. You can edit your details next.</p>}
            {['resume', 'linkedin'].map(kind => {
              const resume = kind === 'resume';
              const imported = setup.documents.includes(kind);
              return <label className="upload" key={kind}>
                {imported ? <Check /> : resume ? <FileUp /> : <Linkedin />}
                <span>{resume ? 'Upload résumé' : 'LinkedIn PDF · Optional'}
                  <small>{resume ? 'PDF, DOCX, TXT or Markdown · 5 MB max' : 'Use LinkedIn’s Save to PDF export · 5 MB max'}</small>
                </span>
                <strong>{imported ? 'Replace' : 'Choose file'}</strong>
                <input type="file" aria-label={resume ? 'Resume file' : 'LinkedIn PDF file'} disabled={busy}
                  accept={resume ? '.pdf,.docx,.txt,.md,.markdown' : '.pdf'} onChange={event => {
                    const file = event.target.files?.[0];
                    event.target.value = '';
                    if (file) upload(kind, file);
                  }} />
              </label>;
            })}
          </> : last ? <p>Your limit includes manual submissions and resets at midnight ({setup.timezone}). Set it to zero to pause. Your Finder threshold is {setup.threshold}/100.</p>
            : <p>{step === 1 ? 'Review your details. You can leave missing fields blank.' : 'Choose what applies. You can skip any question.'}</p>}
          {fields.map(field => <Answer key={field.id} field={field} />)}
          {last && <p className="policy-note">
            <b>{setup.submit_enabled ? 'Live submission is enabled.' : 'Draft only. Live submission is disabled.'}</b>{' '}
            Automatic applications pause for questions, CAPTCHAs, email codes and missing accounts.
          </p>}
          <footer>
            <button className="primary-button" disabled={busy}>
              {busy ? 'Working…' : last ? 'Save and open review' : step ? 'Save and continue' : 'Continue'} <ArrowRight size={18} />
            </button>
            <button type="button" disabled={busy} onClick={() => last ? router.push('/apply') : navigate(step + 1)}>Skip this step</button>
          </footer>
        </form>}
        {later && <>
          <p>{optional && !optional.pending.length && !optional.saved.length
            ? 'No extra questions right now. You can ' : 'These answers help with future drafts. Skip any prompt or '}
            <Link href="/apply">open application review</Link>.</p>
          {optional?.saved.map(item => <OptionalAnswer key={item.id} label={item.label} answer={item.answer}
            busy={busy} onSave={value => saveOptional(item.id, value, true)} />)}
          {optional?.pending.map(q => <OptionalAnswer key={q.id} label={q.prompt} busy={busy}
            onSave={value => saveOptional(q.id, value, false)} />)}
        </>}
      </section>}
    </main>
  </>;
}

function OptionalAnswer({ label, answer, busy, onSave }: {
  label: string; answer?: string; busy: boolean; onSave: (value: string) => void;
}) {
  return <details>
    <summary>{label}</summary>
    <form onSubmit={event => {
      event.preventDefault();
      onSave(String(new FormData(event.currentTarget).get('answer')));
    }}>
      <textarea name="answer" required aria-label="Your answer" defaultValue={answer} maxLength={4000} />
      <button disabled={busy}>{answer ? 'Save changes' : 'Save answer'}</button>
    </form>
  </details>;
}

'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import { ArrowRight, Check, FileUp, Linkedin } from 'lucide-react';
import { api } from '../api';
import { Pip } from '../pip';
import { TopBar } from '../shell';
import type { InterviewQuestion } from '../types';
import './interview.css';

const steps = [
  { id: 'documents', title: 'Your résumé', heading: 'Start with your résumé', fields: [] },
  { id: 'contact', title: 'Contact details', heading: 'How can employers reach you?', fields: ['legal_name', 'email', 'phone', 'city'] },
  { id: 'search', title: 'Job preferences', heading: 'What should Finder look for?', fields: ['target_roles', 'locations', 'salary_floor'] },
  { id: 'eligibility', title: 'Work eligibility', heading: 'When and where can you work?', fields: ['work_authorization', 'sponsorship', 'start_date'] },
  { id: 'automation', title: 'Application controls', heading: 'How hands-off should I be?', fields: ['daily_apply_cap', 'autonomy_level'] },
];
const modes = [
  ['approve_every', 'Ask me every time', 'Review each card and choose Yes or No.'],
  ['auto_ready', 'Apply to ready cards', 'Only when there are no open questions.'],
  ['auto_threshold', 'Apply above my Finder threshold', 'Only ready cards that also meet your score threshold.'],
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

function Answer({ field }: { field: Field }) {
  const { id, question, type, answer } = field;
  if (id === 'autonomy_level') return <fieldset>
    <legend>{question}</legend>
    {modes.map(([value, label, note]) => <label className="mode" key={value}>
      <input type="radio" name={id} value={value} defaultChecked={value === answer} />
      <span>{label}<small>{note}</small></span>
    </label>)}
  </fieldset>;
  return <label>{question}
    {type === 'yes_no' ? <select name={id} defaultValue={answer}>
      <option value="">Skip for now</option><option value="yes">Yes</option><option value="no">No</option>
    </select> : <input name={id} defaultValue={answer} maxLength={4000}
      type={type === 'phone' ? 'tel' : type === 'salary' ? 'number' : type === 'list' ? 'text' : type}
      min={type === 'number' || type === 'salary' ? 0 : undefined} max={type === 'salary' ? 300000 : undefined}
      placeholder={id === 'locations' ? 'Chicago, IL; Remote' : id === 'target_roles' ? 'QA Engineer; Test Lead' : undefined} />}
    {type === 'salary' && <small>Annual USD, for search only.</small>}
  </label>;
}

export default function InterviewPage() {
  const router = useRouter();
  const [step, setStep] = useState(0);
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
    setSetup(await api<Setup>('/profile/onboarding'));
  }

  useEffect(() => {
    const index = steps.findIndex(item => '#' + item.id === location.hash);
    if (index >= 0) setStep(index);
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
    history.replaceState(null, '', '#' + (steps[index]?.id ?? 'later'));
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
        if (!answer || answer === field.answer) continue;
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
    <main className="onboarding">
      <aside>
        <h1><Pip small /> Career setup</h1>
        <nav aria-label="Setup steps">
          {steps.map((item, index) => <button key={item.id} disabled={busy}
            aria-current={step === index ? 'step' : undefined} onClick={() => navigate(index)}>
            <span>{index + 1}</span>{item.title}
          </button>)}
          <button disabled={busy} aria-current={later ? 'step' : undefined}
            onClick={() => navigate(steps.length)}>Optional · Later</button>
        </nav>
      </aside>
      <section aria-busy={busy}>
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
            <p>Import your details to save typing. You can edit them, skip any question or come back later.</p>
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
          </> : last ? <p>Daily limits include manual submissions and reset at midnight ({setup.timezone}). Set zero to pause submissions. Your Finder threshold is {setup.threshold}/100.</p>
            : <p>Leave any field blank to skip it. Saved answers stay in place.</p>}
          {fields.map(field => <Answer key={field.id} field={field} />)}
          {last && <p className="policy-note">
            <b>{setup.submit_enabled ? 'Live submission is enabled.' : 'Draft only. Live submission is disabled.'}</b>{' '}
            Automatic applications pause for questions, CAPTCHAs, email codes and missing accounts.
          </p>}
          <footer>
            <button className="sticker-button" disabled={busy}>
              {busy ? 'Working…' : last ? 'Save and open review' : step ? 'Save and continue' : 'Continue'} <ArrowRight size={18} />
            </button>
            <button type="button" disabled={busy} onClick={() => last ? router.push('/apply') : navigate(step + 1)}>Skip this step</button>
          </footer>
        </form>}
        {later && <>
          <p>These answers help with future drafts. Skip any prompt or <Link href="/apply">open application review</Link>.</p>
          {optional?.saved.map(item => <OptionalAnswer key={item.id} label={item.label} answer={item.answer}
            busy={busy} onSave={value => saveOptional(item.id, value, true)} />)}
          {optional?.pending.map(q => <OptionalAnswer key={q.id} label={q.prompt} busy={busy}
            onSave={value => saveOptional(q.id, value, false)} />)}
        </>}
      </section>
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

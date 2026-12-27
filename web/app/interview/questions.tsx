import { useEffect, useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, Check, Clipboard, Upload } from 'lucide-react';
import { AnimatePresence, motion, MotionConfig, useIsPresent, useReducedMotion } from 'motion/react';
import { api } from '../api';
import { LetterPolicy } from '../letter-policy';
import type { Intake } from './intake-fields';
import { Letter, Pace, Pay, Recency, Roles, Start, Travel, spring } from './animated';
import { Choice, Inputs, Locations, Quote, StandingAnswers, type Control } from './choices';
import './tap.css';

type Step = {
  id: string; title: string; control?: React.ComponentType<Control>;
  inputs?: string[]; defaults?: Intake['values']; optional?: boolean;
};
const steps: Step[] = [
  { id: 'resume', title: 'Start with your résumé' },
  { id: 'target_roles', title: 'Which roles do you want?', control: Roles },
  { id: 'levels.keep', title: 'Which levels should we include?' },
  { id: 'employment_types', title: 'Which types of work would you accept?' },
  { id: 'locations.tiers', title: 'Where would you work?', control: Locations },
  { id: 'willing_to_relocate', title: 'Would you relocate for a job?' },
  { id: 'travel.cut_above', title: 'How much travel is okay?', control: Travel,
    defaults: { 'travel.cut_above': 't11_25', 'travel.rank_lower_above': 't11_25' } },
  { id: 'pay.minimum_annual_usd', title: 'What’s your minimum annual pay?', control: Pay,
    defaults: { 'pay.minimum_annual_usd': 100000 } },
  { id: 'salary_expectation', title: 'What salary should we quote employers?', control: Quote },
  { id: 'start_date', title: 'When can you start?', control: Start },
  { id: 'work_authorization.status', title: 'What’s your US work status?' },
  { id: 'authorized', title: 'Are you authorized to work in the US today?' },
  { id: 'work_authorization.needs_sponsorship', title: 'Will you need visa sponsorship now or later?' },
  { id: 'clearance.held', title: 'Which security clearance do you hold?' },
  { id: 'ever_held_clearance', title: 'Have you ever held a security clearance, including an expired one?', optional: true },
  { id: 'clearance.will_obtain', title: 'Would you obtain a new clearance?' },
  { id: 'has_restrictive_agreement', title: 'Do you have a noncompete or nonsolicitation agreement?', optional: true },
  { id: 'legal_name', title: 'How can employers reach you?', inputs: ['legal_name', 'email', 'phone', 'phone_country', 'phone_country_code'] },
  { id: 'city', title: 'What’s your home address?', inputs: ['street_address', 'city', 'state', 'postal_code', 'country', 'work_countries'] },
  { id: 'linkedin_url', title: 'Which personal details should we reuse?', optional: true,
    inputs: ['linkedin_url', 'website', 'portfolio_url', 'github_url', 'preferred_name', 'date_of_birth', 'gpa', 'languages', 'address_type'] },
  { id: 'criminal_history', title: 'Have you been convicted of a crime?', optional: true },
  { id: 'willing_any_location', title: 'Which rules should Review use?', control: StandingAnswers },
  { id: 'years.experience', title: 'How many years of experience do you have?', inputs: ['years.experience'] },
  { id: 'management_experience', title: 'How many people have you managed?', optional: true },
  { id: 'degree.held', title: 'What’s your highest completed degree?' },
  { id: 'school', title: 'Where did you study?', optional: true, inputs: ['school', 'credential', 'major', 'school_dates'] },
  { id: 'current_company', title: 'What’s your current role, if any?', optional: true, inputs: ['current_company', 'current_title', 'current_start'] },
  { id: 'experience_summary', title: 'What work did you do in your latest role?', inputs: ['experience_summary'] },
  { id: 'posting_age', title: 'How recent should the postings be?', control: Recency },
  { id: 'picks', title: 'How many jobs do you want to review?', control: Pace, defaults: { picks: 10, period: 'week' } },
  { id: 'cover_letters', title: 'How should we handle cover letters?', control: Letter },
  { id: 'eeo_pronouns', title: 'What pronouns do you use?', optional: true },
  { id: 'eeo_gender', title: 'What’s your gender?', optional: true },
  { id: 'eeo_race', title: 'What’s your race?', optional: true },
  { id: 'eeo_ethnicity', title: 'What’s your ethnicity?', optional: true },
  { id: 'eeo_hispanic_or_latino', title: 'Are you Hispanic or Latino?', optional: true },
  { id: 'eeo_veteran', title: 'Are you a protected veteran?', optional: true },
  { id: 'eeo_veteran_spouse', title: 'Are you a military spouse?', optional: true },
  { id: 'eeo_transgender', title: 'Do you identify as transgender?', optional: true },
  { id: 'eeo_sexual_orientation', title: 'What’s your sexual orientation?', optional: true },
  { id: 'eeo_education', title: 'What education level should voluntary surveys report?', optional: true },
  { id: 'eeo_disability', title: 'Do you have a disability or a history of one?', optional: true },
];

function Resume({ data, upload }: { data: Intake; upload: (file: File) => void }) {
  const [paste, show] = useState(false);
  const [text, edit] = useState('');
  return <>
    <p>{data.model ? data.model + ' reads your résumé to suggest answers.' : 'We’ll read your résumé locally.'} Review everything before saving.</p>
    {data.resume_name && <span className="filename"><Check size={18}/> {data.resume_name}</span>}
    {data.resume_warning && <p role="alert">{data.resume_warning}</p>}
    {paste ? <>
      <textarea rows={6} autoFocus aria-label="Résumé text" placeholder="Paste your résumé here" value={text} onChange={e => edit(e.target.value)} />
      <div className="tap-options">
        <button className="pill" disabled={!text.trim()} onClick={() => upload(new File([text.trim()], 'resume.txt', { type: 'text/plain' }))}>Use résumé</button>
        <button className="text-action" onClick={() => show(false)}>Cancel</button>
      </div>
    </> : <div className="tap-options">
      <label className="pill upload"><Upload size={17}/>{data.resume_name ? 'Replace résumé' : 'Upload résumé'}
        <input type="file" aria-label="Resume file" accept=".pdf,.docx,.txt,.md,.markdown" onChange={event => {
          const file = event.target.files?.[0];
          event.target.value = '';
          if (file) upload(file);
        }} />
      </label>
      <button className="pill" onClick={() => show(true)}><Clipboard size={17}/>Paste résumé</button>
    </div>}
    <small>PDF, DOCX, TXT or Markdown · Up to 5 MB. Attach TXT on Ashby and Greenhouse. Use PDF for other job boards.</small>
  </>;
}

function CurrentQuestion({ children }: { children: React.ReactNode }) {
  const present = useIsPresent();
  return <div style={{ display: 'contents' }} aria-hidden={!present} inert={!present}>{children}</div>;
}

function filled(value: unknown) {
  return Array.isArray(value) ? !!value.length : value != null && String(value).trim() !== '';
}

function interviewPath(data: Intake, values: Intake['values']) {
  return steps.filter(({ id }) => {
    if (id === 'resume') return true;
    if (id === 'authorized') return ['work_visa_holder', 'student_visa_opt'].includes(String(values['work_authorization.status'])) || !!data.issues.authorized;
    if (id.startsWith('eeo_') && data.values[id] && !data.edited?.includes(id)) return false;
    if (id === 'school' && (values['degree.held'] === 'none' || data.values.school && !data.edited?.includes(id))) return false;
    if (id === 'current_company' && data.values.current_company && data.values.current_title && !data.edited?.includes(id)) return false;
    if (id === 'experience_summary' && data.values[id] && !data.edited?.includes(id)) return false;
    return !!data.fields[id];
  });
}

export function Interview({ data, update }: { data: Intake; update: (data: Intake) => void }) {
  const [edits, edit] = useState<Intake['values']>({});
  const [letterDirty, setLetterDirty] = useState(false);
  const [visit, revisit] = useState(0);
  const [busy, working] = useState('');
  const [error, fail] = useState('');
  const section = useRef<HTMLElement>(null);
  const reduced = useReducedMotion();
  const path = interviewPath(data, { ...data.values, ...edits });
  const index = Math.max(0, path.findIndex(s => s.id === data.tap_step));
  const { id, title, control: Widget, defaults, optional } = path[index];
  const sectionStart = ['resume', 'salary_expectation', 'legal_name', 'years.experience', 'posting_age', 'eeo_pronouns'];
  const groupOf = (step: Step) => sectionStart.findLastIndex(key => steps.findIndex(s => s.id === key) <= steps.indexOf(step));
  const group = groupOf(path[index]);
  const questions = path.filter(step => groupOf(step) === group);
  const number = questions.indexOf(path[index]) + 1;
  const shown = useRef(0);
  const [pace, setPace] = useState<number[]>([]);
  const minutes = pace.length < 2 ? null : Math.ceil(pace.reduce((a, b) => a + b, 0) / pace.length * (questions.length - number + 1) / 60000);
  const sectionName = ['Search', 'Eligibility', 'Contact', 'Experience', 'Preferences', 'Voluntary disclosures'][group];
  const inputs = path[index].inputs?.filter(key => data.fields[key]);
  const values = { ...defaults, ...data.values, ...edits };
  const control = { data: { ...data, values }, set: (patch: Intake['values']) => edit(prev => ({ ...prev, ...patch })) };
  const singlePick = !Widget && !inputs && !optional && ['boolean', 'choice'].includes(data.fields[id]?.kind);
  const places = ((values['locations.tiers'] ?? []) as string[][]).flat();
  const local = (values.work_modes as string[] ?? []).some(m => m !== 'remote');
  const ready = optional || id === 'resume' || (id === 'salary_expectation' && values.salary_depends) ||
    (inputs ?? [id]).every(key => (inputs && data.optional.includes(key)) || filled(values[key]));
  const valid = ready && !letterDirty && (id !== 'locations.tiers' || (filled(values.work_modes) && (!local || places.some(p => !p.startsWith('remote_')))))
    && (id !== 'willing_to_relocate' || values.willing_to_relocate || !places.includes('anywhere'))
    && (id !== 'start_date' || filled(values.notice_period));
  const last = index === path.length - 1;
  const saving = useRef(false);

  async function send(destination: string, { file, back = false, answers = edits }: {
    file?: File; back?: boolean; answers?: Intake['values'];
  } = {}) {
    if (saving.current) return;
    if (file && (!file.size || file.size > 5000000)) return fail('Choose a nonempty résumé up to 5 MB.');
    const elapsed = performance.now() - shown.current;
    saving.current = true;
    fail('');
    working(file ? 'Reading résumé…' : 'Saving…');
    try {
      const body = new FormData();
      if (file) body.append('file', file);
      const { include_adjacent, ...changed } = answers;
      const submitted = { ...values, ...changed };
      const changes: Intake['values'] = {};
      if (!back) {
        for (const key of Object.keys({ ...defaults, ...changed })) {
          const value = typeof submitted[key] === 'string' ? submitted[key].trim() || null : submitted[key];
          if (data.values[key] !== value) changes[key] = value;
        }
      }
      if (id === 'city' && !back && inputs && Object.keys(changes).length) {
        for (const key of inputs) {
          if (filled(values[key])) changes[key] = String(values[key]).trim();
        }
        changes.location = [changes.city, changes.state, changes.country].filter(Boolean).join(', ');
      }
      const next = await api<Intake>(file ? '/profile/intake/resume' + (data.model ? '?enrich=true' : '') : '/profile/intake', {
        method: 'POST', body: file ? body : JSON.stringify({ edits: changes, include_adjacent: back ? undefined : include_adjacent, tap_step: destination }),
      });
      const gap = destination === 'review' && [...next.missing, ...Object.keys(next.issues)][0];
      if (gap) {
        const step = steps.find(s => s.id === gap || s.inputs?.includes(gap));
        if (step) {
          next.tap_step = step.id;
          fail(next.issues[gap] ?? next.fields[gap].description);
        }
      }
      if (!file && !back && id !== 'resume' && !gap && elapsed < 120000) setPace(previous => [...previous, elapsed]);
      revisit(previous => previous + 1);
      update(next);
      edit({});
      if (destination === 'review' && next.tap_step === 'review') location.hash = 'review';
    } catch (reason) {
      fail(reason instanceof Error ? reason.message : 'Could not save. Try again.');
    } finally {
      saving.current = false;
      working('');
    }
  }

  useEffect(() => {
    shown.current = performance.now();
    window.scrollTo(0, 0);
    section.current?.querySelector<HTMLElement>('fieldset:not([inert]) h1')?.focus({ preventScroll: true });
  }, [id, visit]);

  function advance() {
    if (valid) void send(path[index + 1]?.id ?? 'review');
  }

  function choose(patch: Intake['values']) {
    control.set(patch);
    if (!singlePick || saving.current || id === 'willing_to_relocate' && patch[id] === false && places.includes('anywhere')) return;
    const answers = { ...edits, ...patch };
    const nextPath = interviewPath(data, { ...values, ...patch });
    void send(nextPath[nextPath.findIndex(step => step.id === id) + 1]?.id ?? 'review', { answers });
  }
  useEffect(() => {
    function keyboard(event: KeyboardEvent) {
      const target = event.target as HTMLElement;
      if (event.isComposing || event.defaultPrevented || event.altKey || event.metaKey || event.ctrlKey || busy || event.repeat) return;
      if (event.key === 'Enter' && !target.closest('button, a, textarea, input[type=file], select')) {
        event.preventDefault();
        advance();
      } else if (/^[1-9]$/.test(event.key) && !target.closest('input,textarea,select')) {
        section.current?.querySelectorAll<HTMLButtonElement>(`[data-step="${id}"] [data-pick]`)[Number(event.key) - 1]?.click();
      }
    }
    document.addEventListener('keydown', keyboard);
    return () => document.removeEventListener('keydown', keyboard);
  });
  return <MotionConfig reducedMotion="user">
    <section className="tap" ref={section} aria-busy={!!busy}>
      <header>
        <span>{sectionName} · {number} of {questions.length}
          {minutes && ` · ~${minutes} min left in section`}</span>
        <div className="tap-progress" role="progressbar" aria-label="Interview progress" aria-valuenow={index + 1} aria-valuemax={path.length}>
          <motion.div animate={{ scaleX: (index + 1) / path.length }} transition={spring}/>
        </div>
      </header>
      <AnimatePresence mode="popLayout">
        <motion.fieldset data-step={id} key={visit} disabled={!!busy}
          initial={{ opacity: 0, y: reduced ? 0 : 8 }} animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, pointerEvents: 'none', transition: { duration: .14, ease: 'easeIn' } }}
          transition={{ duration: .22, ease: [.22, 1, .36, 1] }}>
          <CurrentQuestion>
            <h1 tabIndex={-1}>{title}</h1>
            {id === 'resume' ? <Resume data={data} upload={file => send('resume', { file })} />
              : Widget === Letter ? <LetterPolicy onDirty={setLetterDirty}><Letter {...control} /></LetterPolicy>
              : Widget ? <Widget {...control} />
              : inputs ? <Inputs {...control} ids={inputs} />
              : <>
                {singlePick && <p>Choose an answer to continue.</p>}
                <Choice {...control} id={id} set={choose} />
              </>}
            {id === 'willing_to_relocate' && values.willing_to_relocate === false && places.includes('anywhere') &&
              <p role="alert">Go back and replace Anywhere with the places you can work without moving.</p>}
            {id === 'linkedin_url' && <small>We use your birth date for age and birth date questions. Leave Website blank to use LinkedIn instead.</small>}
            {id.startsWith('eeo_') && <button type="button" className="text-action" disabled={!!busy}
              onClick={() => send('review', { answers: Object.fromEntries(path.slice(index)
                .filter(step => step.id.startsWith('eeo_')).map(step => [step.id, 'Decline to answer'])) })}>
              Decline this and remaining disclosures
            </button>}
            {id.startsWith('eeo_') && <small>Optional. Skipping keeps any answers you already saved.</small>}
            {optional && !id.startsWith('eeo_') && <small>Optional · Next skips this question.</small>}
          </CurrentQuestion>
        </motion.fieldset>
      </AnimatePresence>
      {error && <p role="alert">{error}</p>}
      <div className="tap-actions">
        {index > 0 && <button disabled={!!busy} className="text-action" onClick={() => send(path[index - 1].id, { back: true })}><ArrowLeft size={17}/>Back</button>}
        {optional && !last && <button disabled={!!busy} className="text-action"
          onClick={() => send(path[index + 1].id, {back: true})}>Skip for now</button>}
        {(!singlePick || valid) && <button disabled={!!busy || !valid} className="primary-button" onClick={advance}>
          {busy || (last ? 'Review profile' : 'Next')} <ArrowRight size={18}/>
        </button>}
      </div>
      {id.startsWith('eeo_') &&
        <button className="text-action" disabled={!!busy} onClick={() => send('review')}>Skip remaining disclosures</button>}
      <footer>
        <small>{id === 'target_roles' ? 'Enter picks the first match · Add keeps your wording' : '1–9 to pick · Enter to continue'}</small>
        <a href="#review">View profile</a>
      </footer>
    </section>
  </MotionConfig>;
}

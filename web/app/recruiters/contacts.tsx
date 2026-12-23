import { useEffect, useId, useRef, useState } from 'react';
import Link from 'next/link';
import { api } from '../api';

type Person = { name: string; title: string; linkedin_url: string; evidence: string[] };
type Contact = Person & {
  kind: 'recruiter' | 'hiring_manager';
  confidence: 'possible' | 'likely';
  verified_email?: string;
  draft: string;
  connected_at?: string;
};
export type Lookup = {
  job_id: string;
  company: string;
  job_title: string;
  status: 'queued' | 'searching' | 'waiting' | 'found' | 'needs_company' | 'no_match' | 'paused' | 'error';
  contacts: Contact[];
  shared_background: Person[];
  message?: string;
  calls?: number;
  cost_usd?: number | null;
};

const states: Record<Lookup['status'], string> = {
  queued: 'Recruiter lookup queued.',
  searching: 'Looking for recruiters and hiring managers.',
  waiting: 'Waiting for the next free lookup.',
  found: 'Recruiter research complete.',
  needs_company: 'We couldn’t verify the employer from the posting.',
  no_match: 'No recruiter or hiring manager matched this role.',
  error: 'Recruiter lookup could not finish.',
  paused: 'Recruiter lookup paused.',
};

type Job = {id: string; job: {company: string; title: string}};

function lookupId(id: string) {
  return /^finder-\d+$/.test(id) ? id.slice(7) : 'application:' + id;
}

export function useRecruiterLookups(trackConnections = false) {
  const [lookups, setLookups] = useState<Lookup[]>([]);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let running = false;

    async function load() {
      if (running) return;
      clearTimeout(timer);
      running = true;
      try {
        const rows = await api<Lookup[]>('/recruiters', { signal: controller.signal });
        if (controller.signal.aborted) return;
        setLookups(rows);
        if (rows.some(row => row.status === 'queued' || row.status === 'searching' || row.status === 'waiting')) {
          timer = setTimeout(load, rows.some(row => row.status === 'queued' || row.status === 'searching') ? 2000 : 15000);
        } else if (trackConnections && rows.some(row => row.contacts.length)) {
          timer = setTimeout(load, 15_000);
        }
      } catch {
        if (!controller.signal.aborted) timer = setTimeout(load, 15000);
      } finally {
        running = false;
      }
    }
    void load();
    window.addEventListener('focus', load);
    return () => {
      controller.abort();
      clearTimeout(timer);
      window.removeEventListener('focus', load);
    };
  }, [attempt, trackConnections]);

  const dialog = useRef<HTMLDialogElement>(null);
  const [target, setTarget] = useState<Job>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const refreshLookups = () => setAttempt(value => value + 1);
  const selected = target && lookups.find(row => row.job_id === lookupId(target.id));

  async function search(id: string, company_url = '') {
    dialog.current?.querySelector('button')?.focus();
    setError('');
    setBusy(true);
    try {
      const result = await api<Lookup>('/recruiters/' + encodeURIComponent(id), {
        method: 'POST', body: JSON.stringify({company_url}),
      });
      setLookups(rows => [result, ...rows.filter(row => row.job_id !== result.job_id)]);
      refreshLookups();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not start recruiter lookup.');
    } finally {
      setBusy(false);
    }
  }

  function findRecruiter(job: Job) {
    setTarget(job);
    setError('');
    dialog.current?.showModal();
    if (!lookups.some(row => row.job_id === lookupId(job.id))) void search(job.id);
  }

  const recruiterDialog = <dialog ref={dialog} className="recruiter-dialog" aria-label="Recruiter lookup"
    onClose={() => setTarget(undefined)}>
    <header>
      <span>Recruiter outreach</span>
      <button type="button" onClick={() => dialog.current?.close()}>Close <kbd>Esc</kbd></button>
    </header>
    {target && <>
      <h2>{target.job.company} · {target.job.title}</h2>
      {busy ? <p role="status">Checking the employer…</p> : selected && <>
        <RecruiterContacts lookup={selected}/>
        {selected.status === 'needs_company' ? <form onSubmit={event => {
          event.preventDefault();
          void search(target.id, String(new FormData(event.currentTarget).get('company')).trim());
        }}>
          <label>Employer website or LinkedIn company page from the posting
            <input name="company" inputMode="url" maxLength={512} required placeholder="company.com" />
          </label>
          <button type="submit">Check employer</button>
        </form> : ['error', 'no_match', 'paused'].includes(selected.status) &&
          <button type="button" onClick={() => void search(target.id)}>Try again</button>}
      </>}
      {error && <p role="alert">{error} <Link href="/settings#monid">Monid settings</Link></p>}
      {!selected?.contacts.length && <p className="recruiter-disclosure">We check the employer before drafting. Nothing is sent.</p>}
    </>}
  </dialog>;

  return { lookups, refreshLookups, findRecruiter, recruiterDialog, busy };
}

function LinkedIn({ person }: { person: Person }) {
  if (!/^https:\/\/(www\.)?linkedin\.com\/in\/[\w%.-]+\/?$/i.test(person.linkedin_url)) return null;
  return <a href={person.linkedin_url} target="_blank" rel="noopener noreferrer" aria-label={person.name + ' on LinkedIn'}>{person.linkedin_url} ↗</a>;
}

function CopyButton({ label, text }: { label: string; text: string }) {
  const [status, setStatus] = useState('');
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setStatus('Copied');
    } catch {
      setStatus('Select the text to copy it.');
    }
  }
  return <>
    <button type="button" disabled={!text.trim()} onClick={copy}>{label}</button>
    {status && <span role="status">{status}</span>}
  </>;
}

const connectionDate = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', year: 'numeric' });

function Connected({ at }: { at: string }) {
  return <time dateTime={at}>Connected {connectionDate.format(new Date(at))}</time>;
}

function Outreach({ person }: { person: Contact }) {
  const [draft, setDraft] = useState(person.draft);
  return <div className="recruiter-draft">
    {person.connected_at && <strong>Next, message them</strong>}
    <label>Draft outreach
      <textarea aria-label={`Draft for ${person.name}`} rows={5} value={draft} onChange={event => setDraft(event.target.value)} />
    </label>
    <CopyButton key={draft} label="Copy draft" text={draft} />
    <small>Edits stay on this page. Nothing is sent.</small>
  </div>;
}

export function RecruiterContacts({ lookup, showJob = false }: { lookup: Lookup; showJob?: boolean }) {
  const heading = useId();
  return <section className="recruiter-contacts" aria-labelledby={heading}>
    <h2 id={heading}>{showJob ? lookup.company + ' · ' + lookup.job_title : 'Recruiter contacts'}</h2>
    {lookup.calls !== undefined && <small>Monid · {lookup.calls === 0 && lookup.status === 'found' ? 'Cached' :
      lookup.calls + (lookup.calls === 1 ? ' call' : ' calls')} · {lookup.cost_usd == null ? 'Cost unavailable' :
      '$' + lookup.cost_usd.toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 6})}</small>}
    {lookup.status !== 'found' && <p role="status">{lookup.message || states[lookup.status]}</p>}
    {lookup.status === 'found' && lookup.message && <p>{lookup.message}</p>}
    {lookup.contacts.map(person => <div className="recruiter-person" key={lookup.job_id + person.linkedin_url}>
      <div className="recruiter-person-heading">
        <strong>{person.name}</strong>
        <LinkedIn person={person} />
      </div>
      {person.connected_at && <Connected at={person.connected_at} />}
      <p>{person.title}</p>
      <p>{person.confidence === 'likely' ? 'Likely' : 'Possible'} {person.kind === 'recruiter' ? 'recruiter' : 'hiring manager'} match</p>
      {person.verified_email && <div className="recruiter-email">
        <span>{person.verified_email} <small>Verified by Monid</small></span>
        <CopyButton label="Copy work email" text={person.verified_email} />
      </div>}
      {!!person.evidence.length && <details className="recruiter-evidence">
        <summary>Why this person</summary>
        <ul>{person.evidence.map(line => <li key={line}>{line}</li>)}</ul>
      </details>}
      <Outreach person={person} />
    </div>)}
    {!!lookup.shared_background.length && <div className="recruiter-person">
      <h3>Shared background</h3>
      <p>These people share a school or past employer with you.</p>
      {lookup.shared_background.map(person => <div key={person.linkedin_url}>
        <div className="recruiter-person-heading"><strong>{person.name}</strong><LinkedIn person={person} /></div>
        <p>{person.title}</p>
        <ul>{person.evidence.map(line => <li key={line}>{line}</li>)}</ul>
      </div>)}
    </div>}
  </section>;
}

export type FindRecruiter = (job: Job) => void;

function LookupSummary({ lookup }: { lookup: Lookup }) {
  const dates = lookup.contacts.flatMap(person => person.connected_at ? [person.connected_at] : []);
  const latest = dates.sort().at(-1);
  if (latest) return <Connected at={latest} />;
  const count = lookup.contacts.length;
  return count ? count + (count === 1 ? ' match' : ' matches') : lookup.message || states[lookup.status];
}

export function TrackedRecruiters({ lookups, jobs, findRecruiter, busy }: {
  lookups: Lookup[]; jobs: Job[]; findRecruiter: FindRecruiter; busy: boolean;
}) {
  const [id, setId] = useState('');
  if (!lookups.length && !jobs.length) return null;
  const job = jobs.find(item => item.id === id);
  return <section className="tracked-recruiters" aria-labelledby="tracked-recruiters-title">
    <h2 id="tracked-recruiters-title">Recruiter outreach</h2>
    {!!jobs.length && <div className="recruiter-picker">
      <select aria-label="Job for recruiter lookup" value={id} onChange={event => setId(event.target.value)}>
        <option value="">Choose a saved job</option>
        {jobs.map(item => <option key={item.id} value={item.id}>{item.job.company} · {item.job.title}</option>)}
      </select>
      <button type="button" disabled={!job || busy} onClick={() => job && findRecruiter(job)}>Find recruiter</button>
    </div>}
    {lookups.map(lookup => <details key={lookup.job_id}>
      <summary>
        <span>{lookup.company} · {lookup.job_title}</span>
        <small><LookupSummary lookup={lookup} /></small>
      </summary>
      <RecruiterContacts lookup={lookup} />
      {['needs_company', 'paused', 'error', 'no_match'].includes(lookup.status) &&
        <button className="recruiter-retry" type="button" disabled={busy} onClick={() => findRecruiter({
          id: lookup.job_id.startsWith('application:') ? lookup.job_id.slice(12) : 'finder-' + lookup.job_id,
          job: {company: lookup.company, title: lookup.job_title},
        })}>Find recruiter</button>}
      <Link className="recruiter-review-link" href={'/apply?recruiter=' + encodeURIComponent(lookup.job_id)}>View in Review ↗</Link>
    </details>)}
  </section>;
}

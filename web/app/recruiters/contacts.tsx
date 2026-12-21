import { useEffect, useId, useState } from 'react';
import Link from 'next/link';
import { api } from '../api';

type Person = { name: string; title: string; linkedin_url: string; evidence: string[] };
type Contact = Person & {
  kind: 'recruiter' | 'hiring_manager';
  confidence: 'possible' | 'likely';
  verified_email?: string;
  draft: string;
};
export type Lookup = {
  job_id: string;
  company: string;
  job_title: string;
  status: 'queued' | 'searching' | 'waiting' | 'found' | 'no_match' | 'paused' | 'error';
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
  no_match: 'No recruiter or hiring manager matched this role.',
  error: 'Recruiter lookup could not finish.',
  paused: 'Recruiter lookup paused.',
};

export function useRecruiterLookups() {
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
  }, [attempt]);

  return { lookups, refreshLookups: () => setAttempt(value => value + 1) };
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

function Outreach({ person }: { person: Contact }) {
  const [draft, setDraft] = useState(person.draft);
  return <div className="recruiter-draft">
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

export function TrackedRecruiters({ lookups }: { lookups: Lookup[] }) {
  if (!lookups.length) return null;
  return <section className="tracked-recruiters" aria-labelledby="tracked-recruiters-title">
    <h2 id="tracked-recruiters-title">Recruiter outreach</h2>
    {lookups.map(lookup => <details key={lookup.job_id}>
      <summary>
        <span>{lookup.company} · {lookup.job_title}</span>
        <small>{lookup.contacts.length ? lookup.contacts.length + (lookup.contacts.length === 1 ? ' match' : ' matches') : lookup.message || states[lookup.status]}</small>
      </summary>
      <RecruiterContacts lookup={lookup} />
      <Link className="recruiter-review-link" href={'/apply?recruiter=' + encodeURIComponent(lookup.job_id)}>View in Review ↗</Link>
    </details>)}
  </section>;
}

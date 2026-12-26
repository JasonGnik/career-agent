import { useEffect, useId, useRef, useState } from 'react';
import Link from 'next/link';
import { api } from '../api';

type Person = { name: string; title: string; linkedin_url: string; evidence: string[] };
type Contact = Person & {
  kind: 'recruiter' | 'hiring_manager';
  confidence: 'possible' | 'likely';
  verified_email?: string;
  confirmed?: boolean;
  draft?: string;
  connected_at?: string;
  outreach_status?: 'drafted' | 'sent' | 'followed-up' | 'replied';
  follow_up_date?: string | null;
};
export type Lookup = {
  job_id: string;
  enabled: boolean;
  needs_proof?: boolean;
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
  const [loadState, setLoadState] = useState<'loading' | 'loaded' | 'failed'>('loading');
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (busy) return;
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
        setLoadState('loaded');
        if (rows.some(row => row.status === 'queued' || row.status === 'searching' || row.status === 'waiting')) {
          timer = setTimeout(load, rows.some(row => row.status === 'queued' || row.status === 'searching') ? 2000 : 15000);
        } else if (trackConnections && rows.some(row => row.contacts.length)) {
          timer = setTimeout(load, 15_000);
        }
      } catch {
        if (controller.signal.aborted) return;
        setLoadState('failed');
        timer = setTimeout(load, 15000);
      } finally {
        running = false;
      }
    }
    void load();
    window.addEventListener('focus', load);
    const reload = () => setAttempt(value => value + 1);
    window.addEventListener('contact-updated', reload);
    return () => {
      controller.abort();
      clearTimeout(timer);
      window.removeEventListener('focus', load);
      window.removeEventListener('contact-updated', reload);
    };
  }, [attempt, trackConnections, busy]);

  const dialog = useRef<HTMLDialogElement>(null);
  const [target, setTarget] = useState<Job>();
  const [error, setError] = useState('');
  const refreshLookups = () => setAttempt(value => value + 1);
  const selected = target && lookups.find(row => row.job_id === lookupId(target.id));

  async function setEnabled(id: string, enabled: boolean, company_url = '') {
    if (busy) return;
    setError('');
    setBusy(true);
    try {
      const result = await api<Lookup>('/recruiters/' + encodeURIComponent(id), {
        method: 'POST', body: JSON.stringify({enabled, company_url}),
      });
      setLookups(rows => [result, ...rows.filter(row => row.job_id !== result.job_id)]);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not update recruiter lookup.');
    } finally {
      setBusy(false);
    }
  }

  function findRecruiter(job: Job) {
    setTarget(job);
    setError('');
    dialog.current?.showModal();
  }

  function recruiterControls(job: Job) {
    const lookup = lookups.find(row => row.job_id === lookupId(job.id));
    const count = lookup?.contacts.length ?? 0;
    const alumni = lookup?.shared_background.filter(person =>
      person.evidence.some(line => line.startsWith('Shared school:'))).length;
    return <div className="recruiter-controls">
      <button type="button" aria-haspopup="dialog" disabled={busy} onClick={() => findRecruiter(job)}>
        <span>{count ? contactCount(count) : 'Find recruiter'}
          {!!alumni && job.id.startsWith('finder-') && <small>{alumni} from your school</small>}
        </span>
      </button>
      <button type="button" className="recruiter-switch" role="switch" aria-label="Find recruiter"
        aria-checked={!!lookup?.enabled} disabled={busy || loadState !== 'loaded'} onClick={() => {
          findRecruiter(job);
          void setEnabled(job.id, !lookup?.enabled);
        }}/>
    </div>;
  }

  const recruiterDialog = <dialog ref={dialog} className="recruiter-dialog" aria-label="Recruiter lookup"
    onClose={() => setTarget(undefined)}>
    <header>
      <span>Find recruiter</span>
      <button type="button" onClick={() => dialog.current?.close()}>Close <kbd>Esc</kbd></button>
    </header>
    {target && <>
      <h2>{target.job.company} · {target.job.title}</h2>
      <button type="button" className="recruiter-switch" role="switch" aria-label="Find recruiter"
        aria-checked={!!selected?.enabled} disabled={busy || (loadState !== 'loaded' && !selected?.enabled)}
        onClick={() => void setEnabled(target.id, !selected?.enabled)}>
        Find recruiter <span>{busy ? 'Saving…' : selected?.enabled ? 'On' : 'Off'}</span>
      </button>
      {loadState === 'loading' && <p role="status">Loading saved contacts…</p>}
      {loadState === 'failed' && <p role="alert">Couldn’t refresh saved contacts. <button onClick={refreshLookups}>Reload</button></p>}
      {error && <p role="alert">{error} <Link href="/settings#monid">Monid settings</Link></p>}
      {!busy && !error && loadState === 'loaded' && !selected?.enabled && <p className="recruiter-disclosure">Turn on to share the company and job title with Monid for a free search. No one is contacted.</p>}
      {selected?.enabled && (selected.status === 'needs_company' || selected.needs_proof) &&
        <details className="recruiter-proof" open={selected.status === 'needs_company'}>
          <summary>Add a company link to confirm where people work</summary>
          <form onSubmit={event => {
            event.preventDefault();
            void setEnabled(target.id, true, String(new FormData(event.currentTarget).get('company')).trim());
          }}>
            <label>Employer website or LinkedIn company page from the posting
              <input name="company" inputMode="url" maxLength={512} required placeholder="company.com" />
            </label>
            <button type="submit" disabled={busy}>Check employer</button>
          </form>
        </details>}
      {selected && <RecruiterContacts lookup={selected}/>}
      {selected?.enabled && ['error', 'no_match', 'paused'].includes(selected.status) &&
        <button type="button" disabled={busy} onClick={() => void setEnabled(target.id, true)}>Try again</button>}
    </>}
  </dialog>;

  return { lookups, refreshLookups, findRecruiter, recruiterControls, recruiterDialog, busy };
}

function LinkedIn({ person }: { person: Person }) {
  if (!/^https:\/\/(www\.)?linkedin\.com\/in\/[\w%.-]+\/?$/i.test(person.linkedin_url)) return null;
  return <a href={person.linkedin_url} target="_blank" rel="noopener noreferrer" aria-label={person.name + ' on LinkedIn'}>LinkedIn ↗</a>;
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

const intents = ['recruiter', 'manager', 'connection', 'referral', 'follow-up', 'thank-you', 'contact follow-up'] as const;
type OutreachIntent = typeof intents[number];
const intentLabels: Record<OutreachIntent, string> = {
  recruiter: 'Recruiter note', manager: 'Hiring manager note', connection: 'Connection note',
  referral: 'Referral ask', 'follow-up': 'Application follow-up', 'thank-you': 'Interview thank-you',
  'contact follow-up': 'Contact follow-up',
};

function due(person: Contact) {
  return person.follow_up_date && new Date(person.follow_up_date + 'T00:00:00').getTime() <= Date.now();
}

function statusLabel(person: Contact) {
  switch (person.outreach_status) {
    case 'replied': return 'Replied';
    case 'followed-up': return 'Followed up';
    case 'sent': return due(person) ? 'Follow-up due' : 'Sent · follow up ' +
      (person.follow_up_date ? connectionDate.format(new Date(person.follow_up_date + 'T12:00:00')) : 'in five business days');
    default: return 'Drafted';
  }
}

function Outreach({ person, jobId }: { person: Contact; jobId: string }) {
  const [draft, setDraft] = useState(person.draft ?? '');
  const [intent, setIntent] = useState<OutreachIntent>(person.kind === 'recruiter' ? 'recruiter' : 'manager');
  const status = person.outreach_status ?? 'drafted';
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  async function chooseIntent(value: OutreachIntent) {
    setPending(true); setError('');
    try {
      const result = await api<{draft: string}>(`/recruiters/${encodeURIComponent(jobId)}/draft`, {
        method: 'POST', body: JSON.stringify({linkedin_url: person.linkedin_url, intent: value}),
      });
      setIntent(value);
      setDraft(result.draft);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not make this draft.');
    } finally { setPending(false); }
  }
  async function mark(next: 'sent' | 'followed-up' | 'replied') {
    setPending(true); setError('');
    try {
      await api(`/recruiters/${encodeURIComponent(jobId)}/contact-status`, {
        method: 'POST', body: JSON.stringify({linkedin_url: person.linkedin_url, status: next}),
      });
      window.dispatchEvent(new Event('contact-updated'));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not update contact status.');
    } finally { setPending(false); }
  }
  return <div className="recruiter-draft">
    {person.connected_at && <strong>Next, message them</strong>}
    <label>Draft type
      <select aria-label={`Draft type for ${person.name}`} value={intent} disabled={pending} onChange={event => void chooseIntent(event.target.value as OutreachIntent)}>
        {intents.filter(value => value !== 'contact follow-up' || status !== 'drafted').map(value => <option key={value} value={value}>{intentLabels[value]}</option>)}
      </select>
    </label>
    <label>
      <textarea aria-label={`Draft for ${person.name}`} rows={5} readOnly={pending} maxLength={intent === 'connection' ? 299 : undefined} value={draft} onChange={event => setDraft(event.target.value)} />
    </label>
    {intent === 'connection' && <small>{draft.length} / 299</small>}
    {!pending && <CopyButton key={draft} label="Copy draft" text={draft} />}
    {status === 'drafted' && <button type="button" disabled={pending} onClick={() => void mark('sent')}>I sent this</button>}
    {status === 'sent' && (intent === 'contact follow-up'
      ? <button type="button" disabled={pending} onClick={() => void mark('followed-up')}>I followed up</button>
      : <button type="button" disabled={pending} onClick={() => void chooseIntent('contact follow-up')}>Use second draft</button>)}
    {(status === 'sent' || status === 'followed-up') &&
      <button type="button" disabled={pending} onClick={() => void mark('replied')}>Mark replied</button>}
    <small>Edits stay on this page. Copy and send the draft yourself.</small>
    {error && <span role="alert">{error}</span>}
  </div>;
}

export function RecruiterContacts({ lookup, showJob = false }: { lookup: Lookup; showJob?: boolean }) {
  const heading = useId();
  const confirmed = lookup.contacts.filter(person => person.confirmed !== false).length;
  return <section className="recruiter-contacts" aria-labelledby={heading}>
    <h2 id={heading}>{showJob ? lookup.company + ' · ' + lookup.job_title : 'Recruiter contacts'}</h2>
    {!!lookup.contacts.length && <strong>Current employer · {confirmed} confirmed · {lookup.contacts.length - confirmed} unconfirmed</strong>}
    {lookup.calls !== undefined && <small>Monid · {lookup.calls === 0 && lookup.status === 'found' ? 'Cached' :
      lookup.calls + (lookup.calls === 1 ? ' call' : ' calls')} · {lookup.cost_usd == null ? 'Cost unavailable' :
      '$' + lookup.cost_usd.toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 6})}</small>}
    {lookup.status !== 'found' && <p role="status">{lookup.message || states[lookup.status]}</p>}
    {lookup.status === 'found' && lookup.message && <p>{lookup.message}</p>}
    {lookup.contacts.map(person => <div className="recruiter-person" key={lookup.job_id + person.linkedin_url}>
      <div className="recruiter-person-heading">
        <strong>{person.name}</strong>
        <span className="recruiter-confirmation">{person.confirmed === false ? 'Unconfirmed' : 'Confirmed'}</span>
        <LinkedIn person={person} />
      </div>
      {person.connected_at && <Connected at={person.connected_at} />}
      {person.draft && person.confirmed !== false && <strong role="status">{statusLabel(person)}</strong>}
      <p>{person.title}</p>
      {person.confirmed !== false && person.verified_email && <div className="recruiter-email">
        <span>{person.verified_email} <small>Verified by Monid</small></span>
        <CopyButton label="Copy work email" text={person.verified_email} />
      </div>}
      <details className="recruiter-evidence">
        <summary>Why this person</summary>
        <p>{person.confidence === 'likely' ? 'Likely' : 'Possible'} {person.kind === 'recruiter' ? 'recruiter' : 'hiring manager'} match</p>
        {!!person.evidence.length && <ul>{person.evidence.map(line => <li key={line}>{line}</li>)}</ul>}
      </details>
      {person.confirmed !== false && person.draft && <details className="recruiter-evidence">
        <summary>Draft outreach</summary>
        <Outreach person={person} jobId={lookup.job_id} />
      </details>}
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

type FindRecruiter = (job: Job) => void;
export type RecruiterControls = ReturnType<typeof useRecruiterLookups>['recruiterControls'];

function contactCount(count: number) {
  return count + (count === 1 ? ' contact' : ' contacts');
}

function LookupSummary({ lookup }: { lookup: Lookup }) {
  const dates = lookup.contacts.flatMap(person => person.connected_at ? [person.connected_at] : []);
  const latest = dates.sort().at(-1);
  if (latest) return <Connected at={latest} />;
  const count = lookup.contacts.length;
  return count ? contactCount(count) : lookup.message || states[lookup.status];
}

export function TrackedRecruiters({ lookups, jobs, findRecruiter, busy }: {
  lookups: Lookup[]; jobs: Job[]; findRecruiter: FindRecruiter; busy: boolean;
}) {
  const [id, setId] = useState('');
  if (!lookups.length && !jobs.length) return null;
  const job = jobs.find(item => item.id === id);
  const dueCount = lookups.flatMap(item => item.contacts).filter(due).length;
  return <section className="tracked-recruiters" aria-labelledby="tracked-recruiters-title">
    <h2 id="tracked-recruiters-title">Recruiter contacts{dueCount > 0 && ` · ${dueCount} due`}</h2>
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
        {lookup.contacts.filter(person => person.draft && person.confirmed !== false).map(person =>
          <strong key={person.linkedin_url}>{person.name} · {statusLabel(person)}</strong>)}
      </summary>
      <RecruiterContacts lookup={lookup} />
      <button className="recruiter-retry" type="button" disabled={busy} onClick={() => findRecruiter({
        id: lookup.job_id.startsWith('application:') ? lookup.job_id.slice(12) : 'finder-' + lookup.job_id,
        job: {company: lookup.company, title: lookup.job_title},
      })}>Manage lookup</button>
      <Link className="recruiter-review-link" href={'/apply?recruiter=' + encodeURIComponent(lookup.job_id)}>View in Review ↗</Link>
    </details>)}
  </section>;
}

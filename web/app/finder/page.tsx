'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { TopBar } from '../shell';
import type { FinderCriteria, FinderOptions, FinderEvents, FinderJob, FinderProfile, FinderRun, FinderStatus } from '../types';
import { CriteriaForm } from './criteria-form';
import { RunOutcome } from './run-outcome';
import { JobCard, type Decision } from './job-card';
import { active, applyEvents, emptyProgress } from './progress';
import { RunProgress } from './run-progress';
import '../job-card.css';
import './finder.css';

const errorText = (e: unknown) => e instanceof Error ? e.message : 'Could not reach Finder.';
const unread = (jobs: FinderJob[]) => jobs.filter(j => j.status === 'new' && !j.feedback);

export default function FinderPage() {
  return <Suspense fallback={<main className="rv-stage" role="status">Loading Finder…</main>}><Finder /></Suspense>;
}

function Finder() {
  const applicationSearch = useSearchParams().get('view') === 'applications';
  const [screen, setScreen] = useState<'loading' | 'criteria' | 'running' | 'results'>('loading');
  const [criteria, setCriteria] = useState<FinderCriteria | null>(null);
  const [options, setOptions] = useState<FinderOptions | null>(null);
  const [profile, setProfile] = useState<FinderProfile | null>(null);
  const [status, setStatus] = useState<FinderStatus | null>(null);
  const [run, setRun] = useState<FinderRun | null>(null);
  const [view, setView] = useState(emptyProgress);
  const [jobs, setJobs] = useState<FinderJob[]>([]);
  const [reviewed, setReviewed] = useState(0);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const locked = useRef(false);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    const ctrl = new AbortController();
    const opts = { signal: ctrl.signal };
    Promise.all([api<FinderCriteria>('/finder/criteria?view=selections',opts), api<FinderStatus>('/finder/status',opts),
      api<FinderRun | null>('/finder/runs/latest',opts), api<FinderJob[]>('/finder/backlog',opts), api<FinderProfile>('/finder/profile',opts),
      api<FinderOptions>('/finder/options',opts)])
      .then(([c, s, latest, rows, loadedProfile, catalog]) => {
        if (ctrl.signal.aborted) return;
        const queue = unread(rows);
        setOptions(catalog); setProfile(loadedProfile); setCriteria(c); setStatus(s); setRun(latest); setJobs(queue); setReviewed(0); setError('');
        setScreen(latest && active(latest) ? 'running' : !applicationSearch && (queue.length || latest) ? 'results' : 'criteria');
      }).catch(err => { if (!ctrl.signal.aborted) setError(errorText(err)); });
    return () => ctrl.abort();
  }, [applicationSearch, retry]);

  const runId = run?.id;
  useEffect(() => {
    if (screen !== 'running' || !runId) return;
    const ctrl = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let progress = emptyProgress();
    async function poll() {
      try {
        const batch = await api<FinderEvents>(`/finder/runs/${runId}/events?after=${progress.cursor}`, { signal: ctrl.signal });
        if (ctrl.signal.aborted) return;
        progress = applyEvents(progress, batch.events);
        setView(progress); setRun(batch.run); setError('');
        if (batch.has_more || active(batch.run)) timer = setTimeout(poll, batch.has_more ? 0 : 1000);
        else if (applicationSearch) setScreen('results');
        else {
          const rows = await api<FinderJob[]>('/finder/backlog', { signal: ctrl.signal });
          if (!ctrl.signal.aborted) { setJobs(unread(rows)); setReviewed(0); setScreen('results'); }
        }
      } catch (err) {
        if (!ctrl.signal.aborted) { setError(errorText(err)); timer = setTimeout(poll, 3000); }
      }
    }
    void poll();
    return () => { ctrl.abort(); clearTimeout(timer); };
  }, [applicationSearch, screen, runId]);

  async function refreshProfile() {
    const [loaded, current] = await Promise.all([api<FinderProfile>('/finder/profile'), api<FinderStatus>('/finder/status')]);
    setProfile(loaded); setStatus(current); setError('');
  }
  async function find(next: FinderCriteria) {
    if (locked.current || !status?.ready) return;
    locked.current = true; setBusy(true); setError('');
    try {
      const started = await api<FinderRun>('/finder/runs', { method: 'POST', body: JSON.stringify({criteria: next}) });
      setCriteria(next); setRun(started); setView(emptyProgress()); setScreen('running');
    } catch (err) { setError(errorText(err)); }
    finally { locked.current = false; setBusy(false); }
  }
  const job = applicationSearch ? undefined : jobs[0];
  const decide = useCallback(async (feedback: Decision, note?: string) => {
    if (locked.current || !job) return;
    locked.current = true; setBusy(true); setError('');
    try {
      await api('/finder/jobs/' + job.id + '/feedback', { method: 'POST', body: JSON.stringify({feedback, note}) });
      try {
        setJobs(unread(await api<FinderJob[]>('/finder/backlog')));
      } catch {
        setJobs(current => current.slice(1));
        setError('Decision saved. Could not refresh rankings.');
      }
      setReviewed(i => i + 1);
    } catch (err) { setError(errorText(err)); }
    finally { locked.current = false; setBusy(false); }
  }, [job]);
  const counter = (reviewed + 1) + ' of ' + (reviewed + jobs.length);
  return <><TopBar context={<><span>Finder{job && screen === 'results' ? ' · ' + counter : ''}</span>
    {screen === 'results' && <button className="finder-new" disabled={busy} onClick={() => { setScreen('criteria'); setError(''); }}>New search</button>}
    {applicationSearch && screen !== 'results' && <Link className="finder-new" href="/apply">Application review</Link>}</>} />
    <main className="rv-stage">
      {screen === 'loading' && <div className="rv-card" role="status">{error || 'Loading Finder…'} {error &&
        <button className="finder-new" onClick={() => setRetry(v => v + 1)}>Try again</button>}</div>}
      {screen === 'criteria' && options && criteria && status && profile && <CriteriaForm options={options} profile={profile} onImport={refreshProfile} criteria={criteria} status={status} onStatus={setStatus} busy={busy} onFind={find} error={error} applicationSearch={applicationSearch} />}
      {screen === 'running' && run && <RunProgress run={run} view={view} error={error} />}
      {screen === 'results' && applicationSearch && <article className="rv-card">
        <h1>Review your applications</h1>
        <RunOutcome run={run} />
        <Link className="rv-approve" href="/apply">Open application review</Link>
      </article>}
      {screen === 'results' && !applicationSearch && (job ? <JobCard key={job.id} job={job} counter={counter} busy={busy} error={error} onDecide={decide}><RunOutcome run={run} /></JobCard> :
        <article className="rv-card"><p className="rv-kicker">Finder</p><h1>{reviewed ? 'All caught up.' : 'No jobs to review.'}</h1>
          {error && <p className="rv-message" role="alert">{error}</p>}
          <RunOutcome run={run} /></article>)}
    </main></>;
}

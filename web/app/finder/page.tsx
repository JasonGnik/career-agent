'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { TopBar } from '../shell';
import type { FinderCriteria, FinderEvents, FinderJob, FinderRun, FinderStatus } from '../types';
import { CriteriaForm } from './criteria-form';
import { JobCard, type Decision } from './job-card';
import { active, applyEvents, emptyProgress } from './progress';
import { RunProgress } from './run-progress';
import '../review/review.css';
import './finder.css';

const errorText = (e: unknown) => e instanceof Error ? e.message : 'Could not reach Finder.';
const unread = (jobs: FinderJob[]) => jobs.filter(j => j.status === 'new' && !j.feedback);
const failure = (run: FinderRun | null) => run && ['failed','partial','interrupted'].includes(run.status) ? run.message : '';

export default function FinderPage() {
  const [screen, setScreen] = useState<'loading' | 'criteria' | 'running' | 'results'>('loading');
  const [criteria, setCriteria] = useState<FinderCriteria | null>(null);
  const [status, setStatus] = useState<FinderStatus | null>(null);
  const [run, setRun] = useState<FinderRun | null>(null);
  const [view, setView] = useState(emptyProgress);
  const [jobs, setJobs] = useState<FinderJob[]>([]);
  const [index, setIndex] = useState(0);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const locked = useRef(false);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    const ctrl = new AbortController();
    const opts = { signal: ctrl.signal };
    Promise.all([api<FinderCriteria>('/finder/criteria',opts), api<FinderStatus>('/finder/status',opts),
      api<FinderRun | null>('/finder/runs/latest',opts), api<FinderJob[]>('/finder/backlog',opts)])
      .then(([c, s, latest, rows]) => {
        if (ctrl.signal.aborted) return;
        const queue = unread(rows);
        setCriteria(c); setStatus(s); setRun(latest); setJobs(queue); setIndex(0); setError('');
        setScreen(latest && active(latest) ? 'running' : queue.length || latest ? 'results' : 'criteria');
      }).catch(err => { if (!ctrl.signal.aborted) setError(errorText(err)); });
    return () => ctrl.abort();
  }, [retry]);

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
        else {
          const rows = await api<FinderJob[]>('/finder/backlog', { signal: ctrl.signal });
          if (!ctrl.signal.aborted) { setJobs(unread(rows)); setIndex(0); setScreen('results'); }
        }
      } catch (err) {
        if (!ctrl.signal.aborted) { setError(errorText(err)); timer = setTimeout(poll, 3000); }
      }
    }
    void poll();
    return () => { ctrl.abort(); clearTimeout(timer); };
  }, [screen, runId]);

  async function find(next: FinderCriteria) {
    if (locked.current || !status?.ready) return;
    locked.current = true; setBusy(true); setError('');
    try {
      const started = await api<FinderRun>('/finder/runs', { method: 'POST', body: JSON.stringify({criteria: next}) });
      setCriteria(next); setRun(started); setView(emptyProgress()); setScreen('running');
    } catch (err) { setError(errorText(err)); }
    finally { locked.current = false; setBusy(false); }
  }
  const job = jobs[index];
  const decide = useCallback(async (feedback: Decision) => {
    if (locked.current || !job) return;
    locked.current = true; setBusy(true); setError('');
    try {
      await api('/finder/jobs/' + job.id + '/feedback', { method: 'POST', body: JSON.stringify({feedback}) });
      setIndex(i => i + 1);
    } catch (err) { setError(errorText(err)); }
    finally { locked.current = false; setBusy(false); }
  }, [job]);
  useEffect(() => {
    if (screen !== 'results' || !job) return;
    function keydown(e: KeyboardEvent) {
      if (e.repeat || e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || e.isComposing ||
          (e.target instanceof HTMLElement && (e.target.isContentEditable || e.target.closest('textarea,input,select')))) return;
      const key = e.key.toLowerCase();
      if (key === 'y' || key === 's') { e.preventDefault(); void decide(key === 'y' ? 'yes' : 'no'); }
    }
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [screen, job, decide]);
  const counter = (index + 1) + ' of ' + jobs.length;
  return <><TopBar context={screen === 'results' ? <><span>Finder{job ? ' · ' + counter : ''}</span>
    <button className="finder-new" disabled={busy} onClick={() => { setScreen('criteria'); setError(''); }}>New search</button></> : 'Finder'} />
    <main className="rv-stage">
      {screen === 'loading' && <div className="rv-card" role="status">{error || 'Loading Finder…'} {error &&
        <button className="finder-new" onClick={() => setRetry(v => v + 1)}>Try again</button>}</div>}
      {screen === 'criteria' && criteria && status && <CriteriaForm criteria={criteria} status={status} busy={busy} onFind={find} error={error} />}
      {screen === 'running' && run && <RunProgress run={run} view={view} error={error} />}
      {screen === 'results' && (job ? <JobCard job={job} counter={counter} busy={busy} error={error || failure(run)} onDecide={decide} /> :
        <article className="rv-card"><p className="rv-kicker">Finder</p><h1>{jobs.length ? 'All caught up.' : 'No jobs to review.'}</h1>
          {failure(run) && <p role="alert" className="rv-message">{failure(run)}</p>}</article>)}
    </main></>;
}

'use client';

import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { TopBar } from '../shell';
import type { FinderCriteria, FinderEvents, FinderJob, FinderRun } from '../types';
import { CriteriaForm } from './criteria-form';
import { active, applyEvents, emptyProgress, sources } from './progress';
import { RunProgress } from './run-progress';
import './finder.css';

function JobCard({ job, demo, busy, onLabel }: {
  job: FinderJob; demo: boolean; busy: boolean; onLabel: (id: number, label: 'yes' | 'no') => void;
}) {
  return <article className="finder-job" aria-label={job.title + ' at ' + job.company}>
    <header><p className="finder-label">{job.company}</p><h3>{job.title}</h3></header>
    <div className="finder-observation"><h4>{demo ? 'Demo posting' : 'Employer posting'}</h4>
      <p>{job.location} · {job.posted_at ? 'Posted ' + job.posted_at.slice(0, 10) : 'Posting date unknown'}</p>
      <p>{sources[job.route] || job.route} · <a href={job.url} target="_blank" rel="noopener noreferrer">{demo ? 'Example posting link' : 'Posting link'}</a></p>
    </div>
    <div className="finder-judgment"><h4>{demo ? 'Demo judgment' : 'Model judgment'}</h4>
      <p><strong>{job.tier === 'fit' ? 'Fit' : 'Stretch'} · {job.score}/100</strong></p><p>{job.reason}</p></div>
    <div className="finder-actions"><button type="button" className="finder-secondary" aria-pressed={job.status === 'saved'}
      disabled={busy || job.status === 'saved'} onClick={() => onLabel(job.id, 'yes')}>{job.status === 'saved' ? 'Yes · saved' : 'Yes'}</button>
      <button type="button" className="finder-secondary" disabled={busy} onClick={() => onLabel(job.id, 'no')}>No</button></div>
  </article>;
}

function Workspace({ demo, onMode, dirty, criteria }: {
  demo: boolean; onMode: (dry: boolean) => void; dirty: boolean; criteria: FinderCriteria;
}) {
  const [run, setRun] = useState<FinderRun | null>(null);
  const [progress, setProgress] = useState(emptyProgress);
  const [jobs, setJobs] = useState<FinderJob[]>([]);
  const [ready, setReady] = useState(false);
  const [starting, setStarting] = useState(false);
  const [marking, setMarking] = useState<number | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [attempt, setAttempt] = useState(0);
  const latestRead = useRef(0);
  const mode = 'dry_run=' + demo;
  const loadJobs = useCallback(async (signal?: AbortSignal) => {
    const version = ++latestRead.current;
    const rows = await api<FinderJob[]>('/finder/backlog?' + mode, { signal });
    if (!signal?.aborted && version === latestRead.current) setJobs(rows);
  }, [mode]);

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    setReady(false);
    Promise.all([api<FinderRun | null>('/finder/runs/latest?' + mode, { signal }), loadJobs(signal)])
      .then(([latest]) => {
        if (!signal.aborted) { setRun(latest); setProgress(emptyProgress()); setReady(true); }
      })
      .catch(cause => { if (!signal.aborted) setError(cause.message); });
    return () => controller.abort();
  }, [mode, attempt, loadJobs, criteria]);

  const id = run?.id;
  useEffect(() => {
    if (!id || !ready) return;
    const controller = new AbortController();
    const signal = controller.signal;
    let timer: ReturnType<typeof setTimeout>;
    let view = emptyProgress();
    let backlogChanged = false;
    async function poll() {
      try {
        const batch = await api<FinderEvents>(`/finder/runs/${id}/events?after=${view.cursor}`, { signal });
        if (signal.aborted) return;
        view = applyEvents(view, batch.events, batch.run.routes);
        setRun(batch.run); setProgress(view);
        backlogChanged ||= batch.events.some(e => e.kind === 'save');
        if (!batch.has_more && (backlogChanged || !active(batch.run))) {
          await loadJobs(signal);
          backlogChanged = false;
        }
        if (!signal.aborted && (batch.has_more || active(batch.run))) timer = setTimeout(poll, batch.has_more ? 0 : 1000);
      } catch (cause) {
        if (!signal.aborted) setError(cause instanceof Error ? cause.message : 'Could not refresh the run.');
      }
    }
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [id, ready, loadJobs]);

  async function start() {
    setStarting(true); setError(''); setNotice('');
    try {
      const queued = await api<FinderRun>('/finder/runs', { method: 'POST', body: JSON.stringify({ dry_run: demo }) });
      setProgress(emptyProgress()); setRun(queued);
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not start Finder.'); }
    finally { setStarting(false); }
  }

  async function label(id: number, feedback: 'yes' | 'no') {
    setMarking(id); setError(''); setNotice('');
    try {
      await api(`/finder/jobs/${id}/feedback?${mode}`, { method: 'POST', body: JSON.stringify({ feedback }) });
      ++latestRead.current;
      setJobs(rows => feedback === 'no' ? rows.filter(job => job.id !== id)
        : rows.map(job => job.id === id ? { ...job, status: 'saved', feedback } : job));
      setNotice(feedback === 'yes' ? 'Job saved.' : 'Job skipped.');
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not record feedback.'); }
    finally { setMarking(null); }
  }

  return <>
    <div className="finder-controls"><label className="finder-check"><input type="checkbox" checked={demo}
      disabled={starting || marking !== null} onChange={e => onMode(e.target.checked)} />Dry run</label>
      <span className="finder-muted">{demo ? 'Synthetic jobs · $0 spend' : 'Live search · configured spending caps apply'}</span>
      <button className="sticker-button" type="button" disabled={!ready || dirty || starting || active(run)} onClick={start}>
        {starting ? 'Starting…' : demo ? 'Run demo' : 'Run live search'}</button>
    </div>
    {dirty && <p className="finder-muted" role="status">Save your criteria to run this search.</p>}
    {error && <div className="finder-error" role="alert">{error} <button type="button" className="finder-secondary"
      onClick={() => { setError(''); setAttempt(n => n + 1); }}>Try again</button></div>}
    {run && <RunProgress run={run} progress={progress} />}
    <section id="finder-backlog" tabIndex={-1} aria-label="Ranked backlog">
      <div className="finder-heading"><h2>Ranked backlog</h2>{ready && <span className="finder-pill">{jobs.length} jobs</span>}</div>
      {notice && <p role="status">{notice}</p>}
      {!ready ? <p>Loading backlog…</p> : !jobs.length ? <p className="finder-empty">No {demo ? 'demo' : 'live'} jobs in your backlog.</p> :
        <div className="finder-jobs">{jobs.map(job => <JobCard key={job.id} job={job} demo={demo} busy={marking !== null} onLabel={label} />)}</div>}
    </section>
  </>;
}

export default function FinderPage() {
  const [criteria, setCriteria] = useState<FinderCriteria | null>(null);
  const [dirty, setDirty] = useState(false);
  const [demo, setDemo] = useState(true);
  useEffect(() => { setDemo(new URLSearchParams(window.location.search).get('mode') !== 'live'); }, []);
  function selectMode(dry: boolean) {
    const url = new URL(window.location.href);
    if (dry) url.searchParams.delete('mode');
    else url.searchParams.set('mode', 'live');
    window.history.replaceState(null, '', url);
    setDemo(dry);
  }
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    api<FinderCriteria>('/finder/criteria', { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setCriteria(result); })
      .catch(cause => { if (!controller.signal.aborted) setError(cause.message); });
    return () => controller.abort();
  }, [attempt]);

  return <><TopBar context={<Link href="/tracker">Tracker</Link>} />
    <main className="finder-main"><h1>Job finder</h1>
      {error && <div role="alert">{error} <button type="button" className="finder-secondary"
        onClick={() => { setError(''); setAttempt(n => n + 1); }}>Try again</button></div>}
      {criteria ? <><CriteriaForm criteria={criteria} onSaved={setCriteria} onDirty={setDirty} />
        <Workspace key={String(demo)} demo={demo} onMode={selectMode} dirty={dirty} criteria={criteria} /></> :
        !error && <p role="status">Loading criteria…</p>}
    </main></>;
}

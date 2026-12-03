'use client';

import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../../api';
import { TopBar } from '../../shell';
import type { FinderJob } from '../../types';
import { JobCard, type Decision } from '../job-card';
import '../../review/review.css';
import '../finder.css';

type Batch = { total: number; labeled: number; remaining: number; jobs: FinderJob[]; done: boolean };

const errorText = (e: unknown) => e instanceof Error ? e.message : 'Could not reach the labeling deck.';

export default function LabelPage() {
  const [batch, setBatch] = useState<Batch | null>(null);
  const [index, setIndex] = useState(0);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const locked = useRef(false);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    const ctrl = new AbortController();
    api<Batch>('/finder/label-batch', { signal: ctrl.signal })
      .then(rows => { if (!ctrl.signal.aborted) { setBatch(rows); setIndex(0); setError(''); } })
      .catch(err => { if (!ctrl.signal.aborted) setError(errorText(err)); });
    return () => ctrl.abort();
  }, [retry]);

  const job = batch?.jobs[index];
  const decide = useCallback(async (feedback: Decision) => {
    if (locked.current || !job) return;
    locked.current = true; setBusy(true); setError('');
    try {
      const saved = await api<{ remaining: number; labeled: number }>('/finder/labels/' + job.id, {
        method: 'POST', body: JSON.stringify({ label: feedback }),
      });
      setBatch(current => current ? {
        ...current,
        labeled: saved.labeled,
        remaining: saved.remaining,
        jobs: current.jobs.filter(item => item.id !== job.id),
        done: saved.remaining === 0,
      } : current);
      setIndex(0);
    } catch (err) { setError(errorText(err)); }
    finally { locked.current = false; setBusy(false); }
  }, [job]);

  useEffect(() => {
    if (!job) return;
    function keydown(e: KeyboardEvent) {
      if (e.repeat || e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || e.isComposing ||
          (e.target instanceof HTMLElement && (e.target.isContentEditable || e.target.closest('textarea,input,select')))) return;
      const key = e.key.toLowerCase();
      if (key === 'y' || key === 'n') { e.preventDefault(); void decide(key === 'y' ? 'yes' : 'no'); }
    }
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [job, decide]);

  const remaining = batch?.jobs.length ?? 0;
  const total = batch?.total ?? 0;
  const labeled = batch?.labeled ?? 0;
  const counter = remaining ? `${labeled + 1} of ${total}` : `${labeled} of ${total}`;

  return <>
    <TopBar context={<><span>Label jobs{total ? ' · ' + counter : ''}</span>
      <nav className="home-nav"><Link href="/finder">Finder</Link></nav></>} />
    <main className="rv-stage">
      {!batch && <div className="rv-card" role="status">{error || 'Loading labeling deck…'} {error &&
        <button className="finder-new" onClick={() => setRetry(v => v + 1)}>Try again</button>}</div>}
      {batch && job && <JobCard job={job} counter={counter} busy={busy} error={error} mode="label" onDecide={decide} />}
      {batch && !job && <article className="rv-card">
        <p className="rv-kicker">Label jobs</p>
        <h1>{total ? 'All caught up.' : 'No labeling batch is loaded.'}</h1>
        <p>{total
          ? `${labeled} jobs labeled. These answers are eval labels only — they did not queue an application.`
          : 'Load a batch with python -m career_agent.finder label-load, then refresh this page.'}</p>
        {error && <p className="rv-message" role="alert">{error}</p>}
      </article>}
    </main>
  </>;
}

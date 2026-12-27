'use client';

import { LoadState } from '../../load-state';
import Link from 'next/link';
import { redirect } from 'next/navigation';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../../api';
import { CommandBar } from '../../shell';
import type { FinderJob } from '../../types';
import { JobCard, type Decision } from '../job-card';
import '../../job-card.css';
import '../finder.css';

type Batch = { total: number; labeled: number; remaining: number; jobs: FinderJob[]; done: boolean };

const errorText = (e: unknown) => e instanceof Error ? e.message : 'Could not reach the labeling deck.';

export default function LabelPage() {
  if (process.env.NEXT_PUBLIC_CAREER_LABEL_JOBS !== '1') redirect('/finder?view=applications');
  return <LabelDeck />;
}

function LabelDeck() {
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

  const remaining = batch?.jobs.length ?? 0;
  const total = batch?.total ?? 0;
  const labeled = batch?.labeled ?? 0;
  const counter = remaining ? `${labeled + 1} of ${total}` : `${labeled} of ${total}`;

  return <>
    <CommandBar current="Find jobs" />
    <main className="rv-stage">
      {!batch && <LoadState subject="jobs to label" error={error} retry={() => {setError(''); setRetry(v => v + 1);}} />}
      {batch && job && <JobCard job={job} counter={counter} busy={busy} error={error} mode="label" onDecide={decide} />}
      {batch && !job && <article className="rv-card">
        <p className="rv-kicker">Label jobs</p>
        <h1>{total ? 'All caught up.' : 'No jobs to label.'}</h1>
        <p>{total
          ? `${labeled} jobs labeled. Labeling won’t queue applications.`
          : 'Return to your search to find more roles.'}</p>
        <Link href="/finder?view=applications">Find jobs</Link>
        {error && <p className="rv-message" role="alert">{error}</p>}
      </article>}
    </main>
  </>;
}

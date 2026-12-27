import { useSearchParams } from 'next/navigation';
import { LoadState } from '../load-state';
import Link from 'next/link';
import { useEffect, useState, useRef } from 'react';
import { api } from '../api';
import type { FinderJob } from '../types';
import { JobCard, type Decision } from './job-card';
import { searchPath } from './search-path';

export function SearchResults({searchId}: {searchId: string}) {
  const backlog = searchPath('/finder/backlog', searchId);
  const [jobs, setJobs] = useState<FinderJob[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  const locked = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    api<FinderJob[]>(backlog, {signal: controller.signal}).then(setJobs).catch(err => {
      if (!controller.signal.aborted) setError(err.message);
    });
    return () => controller.abort();
  }, [backlog, retry]);

  const [queued, setQueued] = useState<{job:FinderJob; feedback:Decision; note?:string}>();
  const pending = jobs?.filter(job => !job.feedback && job.id !== queued?.job.id) ?? [];
  const saved = jobs?.filter(job => job.feedback === 'yes') ?? [];
  const linked = Number(useSearchParams().get('job'));
  const job = pending.find(item => item.id === linked) ?? pending[0];
  useEffect(() => {
    if (!queued || busy) return;
    const timer = setTimeout(() => void commit(queued), 7000);
    return () => clearTimeout(timer);
  }, [queued, busy]);
  function decide(feedback: Decision, note?: string) {
    if (!job || locked.current) return;
    if (queued) void commit(queued);
    setQueued({job, feedback, note});
  }
  async function commit({job, feedback, note}: NonNullable<typeof queued>) {
    if (!job || locked.current) return;
    locked.current = true;
    setBusy(true);
    setError('');
    try {
      const result = await api<Pick<FinderJob, 'feedback' | 'status'>>(searchPath(`/finder/jobs/${job.id}/feedback`, searchId), {
        method: 'POST', body: JSON.stringify({feedback, note}),
      });
      setJobs(current => current?.map(item => item.id === job.id ? {...item, ...result} : item) ?? null);
      await api<FinderJob[]>(backlog).then(setJobs, () => {});
    } catch {
      setError('Couldn’t save your feedback. Check your connection and try again.');
    } finally {
      setQueued(current => current?.job.id === job.id ? undefined : current);
      locked.current = false;
      setBusy(false);
    }
  }

  return <>
    <nav className="finder-searches" aria-label="Search results">
      <Link href={searchPath('/finder', searchId)}>Search plan</Link>
      <Link href={searchPath('/apply', searchId)}>Open application review</Link>
    </nav>
    {queued && !busy && <div className="undo-toast" role="status">
      {queued.feedback === 'yes' ? 'Saving' : 'Skipping'} {queued.job.company} in 7 seconds
      <button onClick={() => setQueued(undefined)}>Undo</button>
      <button onClick={() => void commit(queued)}>Save now</button>
    </div>}
    {job ? <JobCard key={job.id} job={job} busy={busy} error={error} onDecide={decide}
      counter={`${pending.length} ${pending.length === 1 ? 'job' : 'jobs'} to review`} /> :
      !jobs ? <LoadState subject="search results" error={error} retry={() => {setError(''); setRetry(v => v + 1);}} /> :
      queued ? <p role="status">Finishing your last review…</p> :
      !saved.length && <section className="rv-card"><h1>No new matches</h1>
        <p>Adjust your search plan to find more roles.</p></section>}
    {!!saved.length && <section className="rv-card finder-saved" aria-label="Saved jobs">
      {job || queued ? <h2>Saved in this search</h2> : <>
        <h1>{saved.length} saved {saved.length === 1 ? 'job' : 'jobs'}</h1>
        <p>You’ve reviewed every match. Open a posting below or continue to application review.</p>
      </>}
      <ul>{saved.map(item => <li key={item.id}>
        <a href={item.employer_url || item.url} target="_blank" rel="noreferrer">{item.title}</a> · {item.company}
        {item.saved_in_other_searches?.map(name => <span key={name}> · Saved in {name}</span>)}
      </li>)}</ul>
    </section>}
  </>;
}

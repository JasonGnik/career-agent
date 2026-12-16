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

  const pending = jobs?.filter(job => !job.feedback) ?? [];
  const saved = jobs?.filter(job => job.feedback === 'yes') ?? [];
  const job = pending[0];
  async function decide(feedback: Decision, note?: string) {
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
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save this decision.');
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }

  return <>
    <nav className="finder-searches" aria-label="Search results">
      <Link href={searchPath('/finder', searchId)}>Search criteria</Link>
      <Link href={searchPath('/apply', searchId)}>Open application review</Link>
    </nav>
    {job ? <JobCard key={job.id} job={job} busy={busy} error={error} onDecide={decide}
      counter={`${pending.length} ${pending.length === 1 ? 'job' : 'jobs'} to review`} /> :
      <section className="rv-card">
        <h1>{jobs ? 'No jobs to review.' : error ? 'Could not load results.' : 'Loading results…'}</h1>
        {error && <><p role="alert">{error}</p><button onClick={() => {setError(''); setRetry(value => value + 1);}}>Try again</button></>}
      </section>}
    {!!saved.length && <section className="rv-card finder-saved" aria-label="Saved jobs">
      <h2>Saved in this search</h2>
      <ul>{saved.map(item => <li key={item.id}>
        <a href={item.employer_url || item.url} target="_blank" rel="noreferrer">{item.title}</a> · {item.company}
        {item.saved_in_other_searches?.map(name => <span key={name}> · Saved in {name}</span>)}
      </li>)}</ul>
    </section>}
  </>;
}

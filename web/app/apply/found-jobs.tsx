import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { foundJobStatus, type Deck, type SearchRun } from './state';

export function FoundJobs({deck, refresh, searchStarted, review}: {
  deck:Deck; refresh:() => Promise<void>; searchStarted:(run:SearchRun) => void; review:(id:number) => void
}) {
  const [starting, setStarting] = useState(false);
  const [searchError, setSearchError] = useState('');
  const [prepError, setPrepError] = useState(false);
  const preparing = useRef(false);
  const runStatus = deck.finder_run?.status;
  const searching = starting || runStatus === 'queued' || runStatus === 'running';
  const jobs = deck.found_jobs ?? [];
  const pipeline = new Map((deck.pipeline ?? deck.cards).map(item => [item.finder_id, item]));

  const prepare = useCallback(async () => {
    if (preparing.current) return;
    preparing.current = true;
    setPrepError(false);
    try {
      await api('/apply-deck/prepare', {method:'POST'});
      await refresh();
    } catch {
      setPrepError(true);
    } finally {
      preparing.current = false;
    }
  }, [refresh]);
  useEffect(() => {
    if (deck.unprepared > 0 && !searching) void prepare();
  }, [deck.unprepared, searching, prepare]);

  async function find() {
    setStarting(true);
    setSearchError('');
    try {
      const run = await api<SearchRun>('/finder/runs', {method:'POST'});
      searchStarted(run);
      await refresh();
    } catch {
      setSearchError('Search could not start. Check your saved criteria and search settings in Finder.');
    } finally {
      setStarting(false);
    }
  }

  return <section className="graphite-found" aria-label="Found jobs">
    <header><h2>Found jobs <small>{jobs.length}</small></h2>
      <button disabled={searching} onClick={find}>Find new jobs</button>
    </header>
    <p role="status">{searching ? 'Searching with your saved criteria…'
      : runStatus === 'failed' || runStatus === 'interrupted' ? 'Search stopped. See the run in Finder.'
      : runStatus === 'partial' ? 'Search ended early. Available jobs are listed below.' : ''}</p>
    {searchError && <p role="alert">{searchError} <a href="/finder">Open Finder</a></p>}
    {prepError && <p role="alert">Could not queue preparation. <button onClick={prepare}>Retry preparation</button></p>}
    {jobs.length ? <ul aria-label="Jobs found by Finder">{jobs.map(job => {
      const status = foundJobStatus(job, pipeline.get(job.id));
      return <li key={job.id}><span>{job.company} · {job.title}</span>
        {status === 'Ready to review' ? <button onClick={() => review(job.id)} aria-label={'Review ' + job.title + ' at ' + job.company}>{status}</button>
          : <span>{status}</span>}</li>;
    })}</ul> : <p>No jobs found yet.</p>}
  </section>;
}

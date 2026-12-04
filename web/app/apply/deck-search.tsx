import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { type Deck, type SearchRun } from './state';

export function DeckSearch({deck, refresh, searchStarted}: {
  deck:Deck; refresh:() => Promise<void>; searchStarted:(run:SearchRun) => void
}) {
  const [starting, setStarting] = useState(false);
  const [searchError, setSearchError] = useState('');
  const [prepError, setPrepError] = useState(false);
  const preparing = useRef(false);
  const runStatus = deck.finder_run?.status;
  const searching = starting || runStatus === 'queued' || runStatus === 'running';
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

  return <section className="graphite-search" aria-label="Job search">
    <button disabled={searching} onClick={find}>Find with saved criteria</button>
    <p role="status">{searching ? 'Searching with your saved criteria…'
      : runStatus === 'failed' || runStatus === 'interrupted' ? 'Search stopped. See the run in Finder.'
      : runStatus === 'partial' ? 'Search ended early. Review the available applications.' : ''}</p>
    {searchError && <p role="alert">{searchError} <a href="/finder">Open Finder</a></p>}
    {prepError && <p role="alert">Could not queue preparation. <button onClick={prepare}>Retry preparation</button></p>}
  </section>;
}

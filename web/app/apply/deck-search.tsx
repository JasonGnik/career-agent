import { CheckPostings } from './check-postings';
import { useCallback, useEffect, useEffectEvent, useRef, useState } from 'react';
import { api } from '../api';
import { poolProgress } from '../finder/progress';
import { searchPath } from '../finder/search-path';
import { type Deck, type SearchRun } from './state';

export function DeckSearch({deck, refresh, searchStarted, canRefresh, searchId}: {
  deck:Deck; canRefresh:() => boolean; refresh:() => Promise<void>; searchStarted:(run:SearchRun) => void; searchId: string;
}) {
  const [starting, setStarting] = useState(false);
  const [searchError, setSearchError] = useState('');
  const [prepError, setPrepError] = useState(false);
  const preparing = useRef(false);
  const runStatus = deck.finder_run?.status;
  const progress = !starting && deck.finder_run && poolProgress(deck.finder_run);
  const searching = starting || runStatus === 'queued' || runStatus === 'running';
  const prepare = useCallback(async () => {
    if (preparing.current) return;
    preparing.current = true;
    setPrepError(false);
    try {
      await api(searchPath('/apply-deck/prepare', searchId), {method:'POST'});
      await refresh();
    } catch {
      setPrepError(true);
    } finally {
      preparing.current = false;
    }
  }, [refresh, searchId]);
  // Check the latest capacity without making a target edit trigger preparation.
  const prepareIfRoom = useEffectEvent(() => {
    if (!deck.weekly || deck.weekly.picked < deck.weekly.limit) void prepare();
  });
  useEffect(() => {
    if (deck.unprepared > 0 && !searching) prepareIfRoom();
  }, [deck.weekly?.monday, deck.unprepared, searching]);

  async function find() {
    setStarting(true);
    setSearchError('');
    try {
      const run = await api<SearchRun>(searchPath('/finder/runs', searchId), {method:'POST'});
      searchStarted(run);
      await refresh();
    } catch {
      setSearchError('Search could not start. Check your search plan.');
    } finally {
      setStarting(false);
    }
  }

  return <section className="graphite-search" aria-label="Job search">
    <button disabled={searching} onClick={find}>Find with saved criteria</button>
    <p role="status">{searching ? 'Searching with your saved criteria…'
      : runStatus === 'failed' || runStatus === 'interrupted' ? 'Search stopped. See your plan for details.'
      : runStatus === 'partial' ? 'Search ended early. Review the available applications.'
      : progress ? 'Search complete' : ''}{progress && ` · ${progress}`}</p>
    <CheckPostings refresh={refresh} canRefresh={canRefresh} searching={searching} searchId={searchId}/>
    {searchError && <p role="alert">{searchError} <a href={searchPath('/finder?view=applications', searchId)}>Open plan</a></p>}
    {prepError && <p role="alert">Could not queue preparation. <button onClick={prepare}>Retry preparation</button></p>}
  </section>;
}

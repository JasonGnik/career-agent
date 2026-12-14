import { useCallback, useEffect, useEffectEvent, useRef, useState } from 'react';
import { api } from '../api';
import { type Deck, type SearchRun } from './state';

export function DeckSearch({deck, refresh, searchStarted, canRefresh}: {
  deck:Deck; canRefresh:() => boolean; refresh:() => Promise<void>; searchStarted:(run:SearchRun) => void
}) {
  const [checking, setChecking] = useState(false);
  const [report, setReport] = useState('');
  async function checkQueue() {
    if (!canRefresh()) return;
    setChecking(true);
    try {
      const {counts} = await api<{counts:Record<string,number>}>('/apply-deck/freshness', {method:'POST'});
      const labels: Record<string,string> = {
        needs_you: 'need answers', availability_only: 'checked for availability only',
        changed: 'with other form changes', unavailable: 'could not be checked',
      };
      setReport(Object.entries(counts).map(([key,n]) => n + ' ' + (labels[key] ?? key)).join(' · ') || 'No open postings to check.');
      await refresh();
    } catch {
      setReport('Could not check postings. Try again.');
    } finally {
      setChecking(false);
    }
  }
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
    <button disabled={checking || searching} onClick={checkQueue}>Check open postings</button>
    <p role="status">{checking ? 'Checking public job boards…' : report}</p>
    {searchError && <p role="alert">{searchError} <a href="/finder">Open Finder</a></p>}
    {prepError && <p role="alert">Could not queue preparation. <button onClick={prepare}>Retry preparation</button></p>}
  </section>;
}

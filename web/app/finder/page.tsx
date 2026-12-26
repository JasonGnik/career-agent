'use client';

import { LoadState } from '../load-state';
import { useRouter, useSearchParams } from 'next/navigation';
import { SearchPlan } from './plan';
import type { Deck } from '../apply/state';
import { addRole, selectionWarning } from './selections';
import { Suspense, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { CommandBar } from '../shell';
import type { FinderCriteria, FinderOptions, FinderEvents, FinderProfile, FinderRun, FinderStatus } from '../types';
import { CriteriaForm } from './criteria-form';
import { active, applyEvents, emptyProgress } from './progress';
import { defaultSearch, searchPath } from './search-path';
import { SearchResults } from './search-results';
import '../job-card.css';
import './finder.css';

const errorText = (e: unknown) => e instanceof Error ? e.message : 'Could not reach Finder.';

export default function FinderPage() {
  return <Suspense fallback={<CommandBar current="Find jobs" />}><FinderWorkspace/></Suspense>;
}

function FinderWorkspace() {
  const params = useSearchParams();
  const searchId = params.get('search_id') || defaultSearch;
  const results = params.get('view') === 'results';
  return <>
    <CommandBar current="Find jobs" searchId={searchId} />
    <main className="rv-stage">
      {results ? <SearchResults key={searchId} searchId={searchId} /> :
        <Finder key={searchId} searchId={searchId} />}
    </main>
  </>;
}

function Finder({searchId}: {searchId: string}) {
  const router = useRouter();
  const [editing, setEditing] = useState(useSearchParams().get('setup') === '1');
  const [deck, setDeck] = useState<Deck>();
  const [criteria, setCriteria] = useState<FinderCriteria | null>(null);
  const [options, setOptions] = useState<FinderOptions | null>(null);
  const [profile, setProfile] = useState<FinderProfile | null>(null);
  const [status, setStatus] = useState<FinderStatus | null>(null);
  const [run, setRun] = useState<FinderRun | null>(null);
  const [view, setView] = useState(emptyProgress);
  const [error, setError] = useState('');
  const [starting, setStarting] = useState(false);
  const [cleared, setCleared] = useState(0);
  const locked = useRef(false);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    const ctrl = new AbortController();
    const opts = { signal: ctrl.signal };
    Promise.all([api<FinderCriteria>(searchPath('/finder/criteria?view=selections', searchId), opts), api<FinderStatus>('/finder/status',opts),
      api<FinderRun | null>(searchPath('/finder/runs/latest', searchId), opts), api<FinderProfile>('/finder/profile',opts),
      api<FinderOptions>('/finder/options',opts), api<Deck>(searchPath('/apply-deck', searchId), opts)])
      .then(([c, s, latest, loadedProfile, catalog, queue]) => {
        if (ctrl.signal.aborted) return;
        setDeck(queue); setOptions(catalog); setProfile(loadedProfile); setCriteria(c); setStatus(s); setRun(latest); setError('');
      }).catch(err => { if (!ctrl.signal.aborted) setError(errorText(err)); });
    return () => ctrl.abort();
  }, [retry, searchId]);

  const runId = run && active(run) ? run.id : null;
  useEffect(() => {
    if (!runId) return;
    const ctrl = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let progress = emptyProgress();
    async function poll() {
      try {
        const batch = await api<FinderEvents>(`/finder/runs/${runId}/events?after=${progress.cursor}`, { signal: ctrl.signal });
        if (ctrl.signal.aborted) return;
        progress = applyEvents(progress, batch.events);
        setView(progress); setError('');
        const hasMatches = batch.run.pool_count ?? batch.run.outcome?.saved;
        if (!active(batch.run) && (hasMatches || batch.run.preparation?.picked)) {
          router.push(searchPath('/apply', searchId));
          return;
        }
        setRun(batch.run);
        if (batch.has_more || active(batch.run)) timer = setTimeout(poll, batch.has_more ? 0 : 1000);
      } catch (err) {
        if (!ctrl.signal.aborted) { setError(errorText(err)); timer = setTimeout(poll, 3000); }
      }
    }
    void poll();
    return () => { ctrl.abort(); clearTimeout(timer); };
  }, [runId, router, searchId]);

  async function refreshProfile() {
    const [loaded, current] = await Promise.all([api<FinderProfile>('/finder/profile'), api<FinderStatus>('/finder/status')]);
    setProfile(loaded); setStatus(current); setError('');
  }
  async function onCleared(count: number) {
    setCleared(count);
    setRun(null);
    setError('');
    setDeck(undefined);
    try { setDeck(await api<Deck>(searchPath('/apply-deck', searchId))); }
    catch (err) { setError(errorText(err)); }
  }
  async function find(next: FinderCriteria) {
    if (locked.current || runId || !status?.ready) return;
    locked.current = true; setStarting(true); setCleared(0); setError('');
    try {
      const started = await api<FinderRun>(searchPath('/finder/runs', searchId), { method: 'POST', body: JSON.stringify({criteria: next}) });
      setEditing(false); window.scrollTo(0,0); setCriteria(next); setRun(started); setView(emptyProgress());
    } catch (err) { setError(errorText(err)); }
    finally { locked.current = false; setStarting(false); }
  }
  if (!options || !criteria || !status || !profile) {
    return <LoadState subject="your search" error={error} retry={() => {setError(''); setRetry(v => v + 1);}} />;
  }

  if (editing) {
    return <CriteriaForm criteria={criteria} options={options} profile={profile} onImport={refreshProfile}
      searchId={searchId} status={status} busy={starting} onFind={find} error={error}
      onBack={next => {setCriteria(next); setEditing(false); window.scrollTo(0,0);}} />;
  }

  return <SearchPlan criteria={criteria} options={options} run={run} view={view} deck={deck} searchId={searchId}
    busy={starting} cleared={cleared} onCleared={onCleared} error={error}
    warning={selectionWarning(criteria, !!profile.facts.length) || status.message || (!status.ready ? 'Live runs are disabled on this server.' : '')}
    addTarget={async role => {
      if (locked.current) return;
      locked.current = true;
      setStarting(true); setError('');
      try {
        const next = addRole(criteria, role, Object.keys(options.roles));
        setCriteria(await api<FinderCriteria>(searchPath('/finder/criteria', searchId), {method: 'PUT', body: JSON.stringify(next)}));
      } catch { setError('Couldn’t save this role. Try adding it again.'); }
      finally { locked.current = false; setStarting(false); }
    }}
    edit={() => {setEditing(true); window.scrollTo(0,0);}} start={() => find(criteria)} />;
}

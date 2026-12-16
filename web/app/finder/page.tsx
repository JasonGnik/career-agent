'use client';

import { useRouter, useSearchParams } from 'next/navigation';
import Link from 'next/link';
import { SearchPlan } from './plan';
import type { Deck } from '../apply/state';
import { selectionWarning } from './selections';
import { Suspense, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { CommandBar } from '../shell';
import type { FinderCriteria, FinderOptions, FinderEvents, FinderProfile, FinderRun, FinderStatus } from '../types';
import { CriteriaForm } from './criteria-form';
import { active, applyEvents, emptyProgress } from './progress';
import { SearchSummary } from './run-progress';
import { SearchPicker } from './search-picker';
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
  const router = useRouter();
  const searchId = params.get('search_id') || defaultSearch;
  const mode = params.get('view');
  const plan = mode === 'applications';
  const results = mode === 'results';
  const onSelect = (id: string, created?: boolean) =>
    router.push(searchPath(!created && (plan || results) ? '/finder?view=' + mode : '/finder', id));
  return <>
    <CommandBar current="Find jobs" searchId={searchId} />
    <main className="rv-stage">
      <SearchPicker searchId={searchId} onSelect={onSelect} manage />
      {results ? <SearchResults key={searchId} searchId={searchId} /> :
        <Finder key={searchId} searchId={searchId} plan={plan} />}
    </main>
  </>;
}

function Finder({searchId, plan}: {searchId: string; plan: boolean}) {
  const router = useRouter();
  const [editing, setEditing] = useState(false);
  const [deck, setDeck] = useState<Deck>();
  async function refreshDeck() {
    setDeck(await api<Deck>(searchPath('/apply-deck', searchId)));
  }
  const [criteria, setCriteria] = useState<FinderCriteria | null>(null);
  const [options, setOptions] = useState<FinderOptions | null>(null);
  const [profile, setProfile] = useState<FinderProfile | null>(null);
  const [status, setStatus] = useState<FinderStatus | null>(null);
  const [run, setRun] = useState<FinderRun | null>(null);
  const [view, setView] = useState(emptyProgress);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const locked = useRef(false);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    const ctrl = new AbortController();
    const opts = { signal: ctrl.signal };
    Promise.all([api<FinderCriteria>(searchPath('/finder/criteria?view=selections', searchId), opts), api<FinderStatus>('/finder/status',opts),
      api<FinderRun | null>(searchPath('/finder/runs/latest', searchId), opts), api<FinderProfile>('/finder/profile',opts),
      api<FinderOptions>('/finder/options',opts), plan ? api<Deck>(searchPath('/apply-deck', searchId), opts) : undefined])
      .then(([c, s, latest, loadedProfile, catalog, queue]) => {
        if (ctrl.signal.aborted) return;
        setDeck(queue); setOptions(catalog); setProfile(loadedProfile); setCriteria(c); setStatus(s); setRun(latest); setError('');
      }).catch(err => { if (!ctrl.signal.aborted) setError(errorText(err)); });
    return () => ctrl.abort();
  }, [retry, plan, searchId]);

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
        if (plan && !active(batch.run) && (hasMatches || batch.run.preparation?.picked)) {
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
  }, [runId, plan, router, searchId]);

  async function refreshProfile() {
    const [loaded, current] = await Promise.all([api<FinderProfile>('/finder/profile'), api<FinderStatus>('/finder/status')]);
    setProfile(loaded); setStatus(current); setError('');
  }
  async function find(next: FinderCriteria) {
    if (locked.current || runId || !status?.ready) return;
    locked.current = true; setBusy(true); setError('');
    try {
      const started = await api<FinderRun>(searchPath('/finder/runs', searchId), { method: 'POST', body: JSON.stringify({criteria: next}) });
      setEditing(false); window.scrollTo(0,0); setCriteria(next); setRun(started); setView(emptyProgress());
    } catch (err) { setError(errorText(err)); }
    finally { locked.current = false; setBusy(false); }
  }
  return <>
    {options && criteria && status && profile ?
        plan && !editing ?
          <SearchPlan criteria={criteria} options={options} run={run} view={view} deck={deck} searchId={searchId}
            busy={busy} error={error} refresh={refreshDeck}
            warning={selectionWarning(criteria, !!profile.facts.length) || status.message || (!status.ready ? 'Live runs are disabled on this server.' : '')}
            edit={() => {setEditing(true); window.scrollTo(0,0);}} start={() => find(criteria)} /> :
        <CriteriaForm onBack={plan ? next => {setCriteria(next); setEditing(false); window.scrollTo(0,0);} : undefined} options={options} profile={profile} onImport={refreshProfile} criteria={criteria} searchId={searchId}
          status={status} busy={busy || !!runId} onFind={find} error={error}>
          {!plan && run && <SearchSummary run={run} view={view} searchId={searchId} />}
          {!plan && <div className="finder-search-links"><Link href={searchPath('/finder?view=applications', searchId)}>Search plan</Link></div>}
        </CriteriaForm> :
        <div className="rv-card" role="status">{error || 'Loading Finder…'} {error &&
          <button className="finder-new" onClick={() => setRetry(v => v + 1)}>Try again</button>}</div>}
  </>;
}

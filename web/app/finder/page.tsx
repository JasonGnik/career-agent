'use client';

import { useRouter, useSearchParams } from 'next/navigation';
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
import '../job-card.css';
import './finder.css';

const errorText = (e: unknown) => e instanceof Error ? e.message : 'Could not reach Finder.';

export default function FinderPage() {
  return <><CommandBar current="Find jobs" /><Suspense><Finder/></Suspense></>;
}

function Finder() {
  const router = useRouter();
  const plan = useSearchParams().get('view') === 'applications';
  const [editing, setEditing] = useState(false);
  const [deck, setDeck] = useState<Deck>();
  async function refreshDeck() {
    setDeck(await api<Deck>('/apply-deck'));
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
    Promise.all([api<FinderCriteria>('/finder/criteria?view=selections',opts), api<FinderStatus>('/finder/status',opts),
      api<FinderRun | null>('/finder/runs/latest',opts), api<FinderProfile>('/finder/profile',opts),
      api<FinderOptions>('/finder/options',opts), plan ? api<Deck>('/apply-deck', opts) : undefined])
      .then(([c, s, latest, loadedProfile, catalog, queue]) => {
        if (ctrl.signal.aborted) return;
        setDeck(queue); setOptions(catalog); setProfile(loadedProfile); setCriteria(c); setStatus(s); setRun(latest); setError('');
      }).catch(err => { if (!ctrl.signal.aborted) setError(errorText(err)); });
    return () => ctrl.abort();
  }, [retry, plan]);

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
          router.push('/apply');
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
  }, [runId, plan, router]);

  async function refreshProfile() {
    const [loaded, current] = await Promise.all([api<FinderProfile>('/finder/profile'), api<FinderStatus>('/finder/status')]);
    setProfile(loaded); setStatus(current); setError('');
  }
  async function find(next: FinderCriteria) {
    if (locked.current || runId || !status?.ready) return;
    locked.current = true; setBusy(true); setError('');
    try {
      const started = await api<FinderRun>('/finder/runs', { method: 'POST', body: JSON.stringify({criteria: next}) });
      setEditing(false); window.scrollTo(0,0); setCriteria(next); setRun(started); setView(emptyProgress());
    } catch (err) { setError(errorText(err)); }
    finally { locked.current = false; setBusy(false); }
  }
  return (
    <main className="rv-stage">
      {options && criteria && status && profile ?
        plan && !editing ?
          <SearchPlan criteria={criteria} options={options} run={run} view={view} deck={deck}
            busy={busy} error={error} refresh={refreshDeck}
            warning={selectionWarning(criteria, !!profile.facts.length) || status.message || (!status.ready ? 'Live runs are disabled on this server.' : '')}
            edit={() => {setEditing(true); window.scrollTo(0,0);}} start={() => find(criteria)} /> :
        <CriteriaForm onBack={plan ? next => {setCriteria(next); setEditing(false); window.scrollTo(0,0);} : undefined} options={options} profile={profile} onImport={refreshProfile} criteria={criteria}
          status={status} busy={busy || !!runId} onFind={find} error={error}>
          {!plan && run && <SearchSummary run={run} view={view} />}
        </CriteriaForm> :
        <div className="rv-card" role="status">{error || 'Loading Finder…'} {error &&
          <button className="finder-new" onClick={() => setRetry(v => v + 1)}>Try again</button>}</div>}
    </main>
  );
}

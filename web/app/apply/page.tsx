'use client';
import Link from 'next/link';
import { Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { api, screenshotUrl } from '../api';
import { DeckSearch } from './deck-search';
import { WeeklyTarget } from './weekly-target';
import { ReviewBar, type Filter } from './review-bar';
import { ApplyCard } from './card';
import { RecruiterContacts, useRecruiterLookups } from '../recruiters/contacts';
import { ApplicationIntake } from './intake';
import { SearchPicker } from '../finder/search-picker';
import { defaultSearch, searchPath } from '../finder/search-path';
import { followUpStep, pipelineStage, reviewStack, type Card, type Deck, type PipelineItem } from './state';
import '../job-card.css';
import '../finder/finder.css';
import '../recruiters/contacts.css';
import './style.css';
import './graphite.css';

function filtered(all: Card[], filter: Filter) {
  return filter === 'All' ? all : all.filter(card => (card.status === 'ready') === (filter === 'Ready'));
}

export default function ApplyPage() {
  return <Suspense><ApplyWorkspace /></Suspense>;
}

function ApplyWorkspace() {
  const params = useSearchParams();
  const searchId = params.get('search_id') || defaultSearch;
  return <Apply key={searchId} searchId={searchId} requestedRecruiter={params.get('recruiter')} />;
}

function Apply({searchId, requestedRecruiter}: {searchId: string; requestedRecruiter: string | null}) {
  const router = useRouter();
  const [data,setData] = useState<Deck|null>(null);
  const [opened, setOpened] = useState(false);
  const [lastYes, setLastYes] = useState<string>();
  const { lookups, refreshLookups } = useRecruiterLookups();
  const latestRecruiter = lookups.find(item => item.job_id === (requestedRecruiter || lastYes));
  const [detail, setDetail] = useState<Card>();
  const [selectedId, setSelectedId] = useState<number>();
  const [selected, setSelected] = useState<Filter>('All');
  const tools = useRef<HTMLDialogElement>(null);
  const canLeave = useRef<() => boolean>(null);
  const deciding = useRef(false);
  const [error,setError] = useState('');
  const [retrying, setRetrying] = useState<{id: number; version?: number}>();
  const version = useRef<string | undefined>(undefined);
  const generation = useRef(0);
  const deckStart = useRef<HTMLDivElement>(null);
  const load = useCallback(async (cursor?: {position:number; filter:Filter}) => {
    const id = ++generation.current;
    try {
      const snapshot = await api<Deck>(searchPath('/apply-deck', searchId));
      if (id !== generation.current) return;
      version.current = snapshot.version;
      if (cursor) {
        const queue = filtered(reviewStack(snapshot.cards), cursor.filter);
        setSelectedId(queue[Math.min(cursor.position, queue.length) - 1]?.finder_id);
      }
      setData(snapshot);
      setError('');
    } catch (e) {if (id === generation.current) setError(e instanceof Error ? e.message : 'Could not load deck.');}
  }, [searchId]);
  const refresh = useCallback(() => load(), [load]);
  const awaitingWork = !!(data?.counts.preparing || data?.counts.filling ||
    ['queued', 'running'].includes(data?.finder_run?.status ?? '') ||
    data?.pipeline?.some(item => ['preparing', 'filling'].includes(item.status)));
  useEffect(() => {
    setSelectedId(Number(new URLSearchParams(location.search).get('card')) || undefined);
    const initial = setTimeout(() => void refresh(), 0);
    return () => {clearTimeout(initial); generation.current++;};
  }, [refresh]);
  useEffect(() => {
    let checking = false;
    const timer = setInterval(async () => {
      if (checking || deciding.current || document.hidden) return;
      checking = true;
      const start = generation.current;
      try {
        const result = await api<{version:string}>('/apply-deck/version');
        if (start !== generation.current) return;
        if (result.version !== version.current) await refresh();
        else setError(message => message === 'Could not check for queue updates.' ? '' : message);
      } catch {
        if (start === generation.current) setError('Could not check for queue updates.');
      } finally {
        checking = false;
      }
    }, awaitingWork ? 750 : 4000);
    return () => clearInterval(timer);
  }, [refresh, awaitingWork]);
  function targetSaved(target: {limit: number; revision: number}) {
    setData(current => current?.weekly && current.weekly.revision < target.revision
      ? {...current, weekly: {...current.weekly, daily_limit: undefined, ...target}} : current);
    void refresh();
  }
  const pipeline: PipelineItem[] = data?.pipeline ?? data?.cards ?? [];
  const lastApproved = lastYes ? pipeline.find(item => String(item.finder_id) === lastYes) : undefined;
  const approval = lastApproved && pipelineStage(lastApproved);
  const recoverable = pipeline.filter(item => item.can_retry_preparation);
  const pauses = pipeline.filter(item => ['captcha_pending', 'awaiting_verification'].includes(item.status));
  const receipts = pipeline.filter(item => item.status === 'verification_pending');
  const manual = pipeline.filter(item => pipelineStage(item)?.group === 'Needs attention / manual' &&
    !['verification_pending', 'captcha_pending', 'awaiting_verification'].includes(item.status)).length;
  const all = reviewStack(data?.cards ?? []);
  const questions = all.filter(item => item.status === 'needs_you' || item.status === 'awaiting_answer');
  const prepared = all.filter(item => item.status === 'ready').length;
  const preparing = data?.counts.preparing || pipeline.some(item => item.status === 'preparing');
  const showTracker = manual > 0 || !!data?.counts.filling;
  const searching = ['running', 'queued'].includes(data?.finder_run?.status ?? '');
  const cards = filtered(all, selected);
  const summary = cards.find(item => item.finder_id === selectedId) ?? (retrying == null ? cards[0] : undefined);
  const position = summary ? cards.indexOf(summary) + 1 : 0;
  const card = summary?.has_form === undefined ? summary :
    detail?.finder_id === summary.finder_id && detail.version === summary.version ? detail : undefined;
  useEffect(() => {
    if (summary?.has_form === undefined) return;
    const controller = new AbortController();
    api<Card>('/apply-deck/' + summary.finder_id + '/detail', {signal:controller.signal})
      .then(result => {
        if (result.version === summary.version) setDetail(result);
        else void refresh();
      }).catch(e => {
        if (!controller.signal.aborted) {
          version.current = undefined;
          setError(e.message);
        }
      });
    return () => controller.abort();
  }, [summary, refresh]);
  // Keep the open draft selected when another preparation finishes ahead of it.
  useEffect(() => {if (data && retrying == null) setSelectedId(summary?.finder_id);}, [data, summary?.finder_id, retrying]);
  useEffect(() => {
    const recovered = data?.cards.find(item => item.finder_id === retrying?.id);
    if (recovered && recovered.status !== 'preparing' && recovered.version !== retrying?.version) setRetrying(undefined);
  }, [data, retrying]);
  function filter(name: Filter) {
    if (card && name !== 'All' && (name === 'Ready') !== (card.status === 'ready') && !canLeave.current?.()) return;
    setSelected(name);
    deckStart.current?.querySelector('article')?.focus();
  }
  function next() {
    if (deciding.current || !canLeave.current?.()) return;
    setSelectedId(cards[position % cards.length].finder_id);
    requestAnimationFrame(() => deckStart.current?.querySelector('article')?.focus());
  }
  const live = !!data?.submit_enabled && !card?.offline;
  const workdayDraft = !!data?.workday_draft_only && card?.job.ats === 'workday' && !card.offline;
  async function saveDecision(body: object) {
    if (!card || deciding.current) return;
    deciding.current = true;
    generation.current++; // An earlier poll must not replace the card during feedback.
    try {
      await api('/apply-deck/' + card.finder_id + '/decision', {method: 'POST', body: JSON.stringify(body)});
      const advance = card.status === 'awaiting_answer' || !('action' in body) || body.action !== 'save';
      await load(advance ? {position, filter:selected} : undefined);
      if ('action' in body && body.action === 'accept') {
        setLastYes(String(card.finder_id));
        refreshLookups();
      }
    } finally {
      deciding.current = false;
    }
  }
  async function retryPreparation(id?: number) {
    if (id == null || deciding.current || card && !canLeave.current?.()) return;
    deciding.current = true;
    generation.current++;
    try {
      await api('/apply-deck/' + id + '/retry', {method:'POST'});
      setSelected('All');
      setSelectedId(id);
      setRetrying({id, version:data?.cards.find(item => item.finder_id === id)?.version});
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not retry preparation.');
    } finally {
      deciding.current = false;
    }
  }
  return <main className="graphite">
    <ReviewBar position={position} total={cards.length} selected={selected} filter={filter} searchId={searchId}
      counts={{All:all.length, Ready:prepared, 'Missing facts':questions.length}}
      next={cards.length > 1 ? next : undefined} tools={() => {setOpened(true); tools.current?.showModal();}}/>
      <SearchPicker searchId={searchId} onSelect={id => {
        if (!card || canLeave.current?.()) router.push(searchPath('/apply', id));
      }}/>
      {!!pauses.length && <div className="graphite-pauses">
        {pauses.map(item => <p key={item.id ?? item.finder_id} role="alert">
          <strong>{item.status === 'captcha_pending' ? 'CAPTCHA needs you' : 'Verification required'} · {item.job.company} · {item.job.title}</strong>
          <span>{followUpStep(item)}</span>
        </p>)}
      </div>}
      {error && <p role="alert">{error}</p>}
      {!!recoverable.length && <section className="graphite-pauses" aria-label="Applications that need preparation">
        {recoverable.map(item => <p key={item.finder_id}>
          <strong>{item.job.company} · {item.job.title}</strong>
          <span>{item.reason}</span>
          <button className="finder-new" disabled={retrying != null} onClick={() => void retryPreparation(item.finder_id)}>
            Re-prepare application
          </button>
        </p>)}
      </section>}
      <div ref={deckStart} className="graphite-deck">
        {lastApproved && approval && <section className="fill-progress" aria-label="Last approved application">
          <div role="status">
            <strong>{lastApproved.status === 'filling' ? 'Filling the application…' :
              lastApproved.status === 'dry_run_filled' && !lastApproved.missing_labels?.length ? 'Filled, not submitted' : approval.status}</strong>
            <span>{lastApproved.job.company} · {lastApproved.job.title}</span>
            {approval.group === 'Needs attention / manual' && lastApproved.reason && <p>{lastApproved.reason}</p>}
          </div>
          {lastApproved.screenshot ? <a href={screenshotUrl(lastApproved.screenshot)} target="_blank" rel="noreferrer">
            {approval.group === 'Approved, filled as a dry run (not submitted)' ? 'View filled form' : 'View form screenshot'}</a>
            : approval.group === 'Needs attention / manual' && <Link href="/tracker">View next steps</Link>}
        </section>}
        {requestedRecruiter && latestRecruiter && <RecruiterContacts lookup={latestRecruiter} showJob />}
        {card ? <ApplyCard key={card.finder_id + '-' + card.version} card={card} live={live} workdayDraft={workdayDraft} saveDecision={saveDecision} refresh={refresh}
          canLeave={canLeave} recruiter={lookups.find(item => item.job_id === String(card.finder_id) && item.job_id !== requestedRecruiter)}/> :
          summary ? <p role="status">Loading card…</p> :
          selected !== 'All' ? <section className="graphite-empty"><h1>{selected === 'Ready' ? 'No ready cards.' : 'No open questions.'}</h1>
            <p>Choose All to review the full deck.</p></section> :
          <section className="graphite-empty" role="status">
            <div className="flow-label">Applications</div>
            <h1>{!data ? 'Loading applications…' : preparing ? 'Preparing your applications…' : searching ? 'Finding jobs…' : 'No cards to review.'}</h1>
            {data && !pauses.length && <p>{preparing || searching ? 'Your first match will appear here automatically.' : data.counts.filling ? 'Approved applications are being filled.'
              : data.weekly && data.weekly.picked >= data.weekly.limit ? 'Weekly limit reached. Preparation resumes Monday.'
              : data.unprepared ? 'Remaining jobs need a confirmed open posting.' : manual ? 'Open Tracker to finish applications on the employer’s site.' : 'Start a search to bring new matches here.'}</p>}
            {data && !preparing && !searching && <Link className="primary-button" href={showTracker ? '/tracker' : searchPath('/finder?view=applications', searchId)}>
              {showTracker ? 'Open Tracker' : 'See search plan'} →</Link>}
          </section>}
        {data && <div className="review-hint">
          <span>{live ? 'Live submission enabled' : workdayDraft ? 'Workday draft only' : 'DRY RUN — submit disabled'}</span>
          {data.weekly && <WeeklyTarget weekly={data.weekly} onSaved={targetSaved} onConflict={refresh} searchId={searchId}/>}
          {manual > 0 && <Link href="/tracker">{manual} for manual review in Tracker ↗</Link>}
          {card && <span>N no · Y yes · A answers · M missing fact · J full posting · Esc close</span>}
        </div>}
        {!requestedRecruiter && latestRecruiter && <RecruiterContacts lookup={latestRecruiter} showJob />}
        {!!receipts.length && <Link className="review-receipts" href="/tracker">{receipts.length} awaiting email verification ↗</Link>}
      </div>
    <dialog ref={tools} aria-label="Review tools" className="review-setup">
      <header>
        <div className="flow-label">Application setup</div>
        <button onClick={() => tools.current?.close()}>Close</button>
      </header>
      <div className="graphite-support">
        <div className="setup-status">
          <Link href={searchPath('/finder?view=applications', searchId)}>Search plan →</Link>
          <Link href="/finder/label">Label jobs</Link>
          {data && !live && !workdayDraft && <span>{data.placeholder_files === false ? 'Dry run skips attachments' : 'Dry run uses placeholder attachments'}</span>}
          {!!data?.cost_usd && <span>${data.cost_usd.toFixed(4)} spent</span>}
        </div>
        {data && <DeckSearch deck={data} refresh={refresh} searchId={searchId} canRefresh={() => !card || !!canLeave.current?.()} searchStarted={run => {
          generation.current++;
          setData(previous => previous && {...previous, finder_run:run});
        }}/>}
        {opened && <ApplicationIntake/>}
      </div>
    </dialog>
  </main>;
}

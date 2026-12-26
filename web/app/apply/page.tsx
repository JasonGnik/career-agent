'use client';
import { LoadState } from '../load-state';
import { CommandBar } from '../shell';
import Link from 'next/link';
import { Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { api, accountUrl } from '../api';
import { DeckSearch } from './deck-search';
import { ReviewBar, type Filter } from './review-bar';
import { ApplyCard } from './card';
import { companySiteLink } from './company-site';
import { RecruiterContacts, useRecruiterLookups } from '../recruiters/contacts';
import { ClearJobs } from '../finder/clear-jobs';
import { defaultSearch, searchPath } from '../finder/search-path';
import { followUpStep, pipelineStage, preparationIssue, reviewStack, type Card, type Deck, type PipelineItem } from './state';
import '../job-card.css';
import '../finder/finder.css';
import '../recruiters/contacts.css';
import './graphite.css';

function completionSound() {
  if (!window.AudioContext) return;
  const context = new AudioContext();
  const tone = context.createOscillator();
  const volume = context.createGain();
  const now = context.currentTime;
  tone.frequency.value = 660;
  volume.gain.setValueAtTime(0, now);
  volume.gain.linearRampToValueAtTime(0.035, now + 0.01);
  volume.gain.exponentialRampToValueAtTime(0.0001, now + 0.22);
  tone.connect(volume).connect(context.destination);
  tone.onended = () => void context.close();
  tone.start();
  tone.stop(now + 0.23);
}

function filtered(all: Card[], filter: Filter) {
  return filter === 'All' ? all : all.filter(card => (card.status === 'ready') === (filter === 'Ready'));
}

export default function ApplyPage() {
  return <Suspense><ApplyWorkspace /></Suspense>;
}

function VerificationAction({item}: {item: PipelineItem}) {
  const [working, setWorking] = useState(false);
  const [message, setMessage] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const prompt = item.handoff;
  if (!prompt || !item.finder_id) return null;
  const focus = prompt.kind === 'focus';
  const link = prompt.kind === 'link';
  async function respond() {
    if (!prompt || working) return;
    const value = input.current?.value.trim();
    if (!focus && !value) {
      input.current?.focus();
      return;
    }
    setMessage('');
    setWorking(true);
    try {
      await api('/apply-deck/' + item.finder_id + '/handoff', {
        method: 'POST', body: JSON.stringify({id: prompt.id, value}),
      });
      if (input.current) input.current.value = '';
      setMessage(focus ? 'Opening the employer window…' : 'Checking with the employer…');
    } catch (e) {
      setMessage(e instanceof Error ? e.message : 'Could not continue verification.');
    } finally {
      setWorking(false);
    }
  }
  const label = link ? 'Activation link' : 'Verification code';
  return <span className="verification-action">
    {!focus && <input ref={input} autoComplete="off" spellCheck={false} aria-label={label}
      placeholder={label} maxLength={link ? 4096 : 12} disabled={working}
      onKeyDown={e => {if (e.key === 'Enter') {e.preventDefault(); void respond();}}}/>}
    <button type="button" className="finder-new" disabled={working} onClick={() => void respond()}>
      {focus ? 'Show security check' : link ? 'Use link' : 'Use code'}
    </button>
    {message && <span role="status">{message}</span>}
  </span>;
}

function ApplyWorkspace() {
  const params = useSearchParams();
  const searchId = params.get('search_id') || defaultSearch;
  return <Apply key={searchId} searchId={searchId} requestedRecruiter={params.get('recruiter')} />;
}

function Apply({searchId, requestedRecruiter}: {searchId: string; requestedRecruiter: string | null}) {
  const [data,setData] = useState<Deck|null>(null);
  const [finished, setFinished] = useState(false);
  const [sound, setSound] = useState(false);
  useEffect(() => setSound(localStorage.getItem('review-completion-sound') === 'on'), []);
  useEffect(() => { if (finished && sound) completionSound(); }, [finished]);
  const [lastYes, setLastYes] = useState<string>();
  const { lookups, refreshLookups, recruiterControls, recruiterDialog } = useRecruiterLookups();
  const latestRecruiter = lookups.find(item => item.job_id === (requestedRecruiter || lastYes));
  const [detail, setDetail] = useState<Card>();
  const [preview, setPreview] = useState<Card>();
  const [selectedId, setSelectedId] = useState<number>();
  const [selected, setSelected] = useState<Filter>('All');
  const canLeave = useRef<() => boolean>(null);
  const deciding = useRef(false);
  const [advancing, setAdvancing] = useState<number>();
  const [skipped, setSkipped] = useState<{id:number; version:number; company:string}>();
  useEffect(() => {
    if (!skipped) return;
    const timer = setTimeout(() => setSkipped(undefined), 12000);
    return () => clearTimeout(timer);
  }, [skipped]);
  const [error,setError] = useState('');
  const [queuing, setQueuing] = useState(false);
  const [retryMessage, setRetryMessage] = useState('');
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
      if (reviewStack(snapshot.cards).length) setFinished(false);
      else if (cursor && !snapshot.counts.preparing && !snapshot.pipeline?.some(item => item.status === 'preparing')
        && !['running', 'queued'].includes(snapshot.finder_run?.status ?? '')) {
        setSelected('All');
        setFinished(true);
      }
      setData(snapshot);
      setError('');
    } catch {
      if (id === generation.current) setError('Couldn’t refresh applications. Try again in a moment.');
    }
  }, [searchId]);
  const refresh = useCallback(() => load(), [load]);
  const awaitingWork = !!((detail?.finder_id === selectedId && detail?.draft_pending) || data?.counts.preparing || data?.counts.filling ||
    ['queued', 'running'].includes(data?.finder_run?.status ?? '') ||
    data?.pipeline?.some(item => ['preparing', 'filling', 'captcha_pending', 'awaiting_verification'].includes(item.status)));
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
  const pipeline: PipelineItem[] = data?.pipeline ?? data?.cards ?? [];
  const lastApproved = lastYes ? pipeline.find(item => String(item.finder_id) === lastYes) : undefined;
  const approval = lastApproved && pipelineStage(lastApproved);
  const [dismissed, setDismissed] = useState<string[]>([]);
  const noticeKey = (item: PipelineItem) => JSON.stringify([item.id ?? item.finder_id, item.status, item.reason, item.accepted_at, item.handoff?.id]);
  const notices = pipeline.filter(item => !dismissed.includes(noticeKey(item)));
  const dismiss = (item: PipelineItem) => <button className="finder-new"
    aria-label={`Dismiss notice for ${item.job.company} · ${item.job.title}`}
    onClick={() => setDismissed(keys => [...keys, noticeKey(item)])}>Dismiss</button>;
  const recoverable = notices.filter((item): item is PipelineItem & {finder_id:number} =>
    item.can_retry_preparation === true && item.finder_id != null);
  const delayed = pipeline.filter(item => item.status === 'preparing' && item.retry_at);
  const limited = recoverable.filter(item => item.reason?.includes('HTTP 429') || item.reason?.includes('still limiting requests')).length;
  const pauses = notices.filter(item => ['captcha_pending', 'awaiting_verification'].includes(item.status));
  const receipts = pipeline.filter(item => item.status === 'verification_pending');
  const manual = pipeline.filter(item => pipelineStage(item)?.group === 'Needs attention / manual' &&
    !['verification_pending', 'captcha_pending', 'awaiting_verification'].includes(item.status)).length;
  const all = reviewStack(data?.cards ?? []).filter(item => item.finder_id !== advancing);
  const questions = all.filter(item => item.status === 'needs_you' || item.status === 'awaiting_answer');
  const prepared = all.filter(item => item.status === 'ready').length;
  const preparing = data?.counts.preparing || pipeline.some(item => item.status === 'preparing');
  const showActivity = manual > 0 || !!data?.counts.filling;
  const searching = ['running', 'queued'].includes(data?.finder_run?.status ?? '');
  const cards = filtered(all, selected);
  const summary = cards.find(item => item.finder_id === selectedId) ?? cards[0];
  const activeId = summary?.has_form !== undefined && !summary.offline ? summary.finder_id : undefined;
  useEffect(() => {
    if (!activeId) return;
    let active = true;
    api<{changed: boolean}>(`/apply-deck/${activeId}/extract`, {method: 'POST'}).then(result => {
      if (!active || !result.changed || deciding.current) return;
      setSelectedId(activeId);
      void refresh();
    }).catch(() => {}); // The local brief and fit remain available offline.
    return () => {active = false;};
  }, [activeId, refresh]);
  const position = summary ? cards.indexOf(summary) + 1 : 0;
  const card = summary?.has_form === undefined ? summary : [detail, preview].find(item =>
    item?.finder_id === summary.finder_id && item.version === summary.version && item.status === summary.status);
  const upcoming = card && card === detail && cards.length > 1 ? cards[position % cards.length] : undefined;
  useEffect(() => {
    if (upcoming?.has_form === undefined) return;
    const controller = new AbortController();
    api<Card>('/apply-deck/' + upcoming.finder_id + '/detail', {signal:controller.signal})
      .then(result => {
        if (!controller.signal.aborted && result.version === upcoming.version) setPreview(result);
      }).catch(() => {});
    return () => controller.abort();
  }, [upcoming]);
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
  function filter(name: Filter) {
    if (card && name !== 'All' && (name === 'Ready') !== (card.status === 'ready') && !canLeave.current?.()) return;
    setSelected(name);
    deckStart.current?.querySelector('article')?.focus();
  }
  function jump(index: number) {
    if (deciding.current || canLeave.current?.() === false) return;
    setSelectedId(cards[index].finder_id);
    requestAnimationFrame(() => deckStart.current?.querySelector('article')?.focus());
  }
  useEffect(() => {
    function navigate(event: KeyboardEvent) {
      if (cards.length < 2 || event.defaultPrevented || event.altKey || event.metaKey || event.ctrlKey ||
          event.shiftKey || event.isComposing || document.querySelector('dialog[open], :popover-open') ||
          event.target instanceof HTMLElement && event.target.closest('input, select, textarea, [contenteditable=true]')) return;
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
      event.preventDefault();
      jump((position + cards.length - (event.key === 'ArrowLeft' ? 2 : 0)) % cards.length);
    }
    window.addEventListener('keydown', navigate);
    return () => window.removeEventListener('keydown', navigate);
  });
  const live = !!data?.submit_enabled && !card?.offline;
  const workdayDraft = !!data?.workday_draft_only && card?.job.ats === 'workday' && !card.offline;
  async function undoSkip() {
    if (!skipped || deciding.current || canLeave.current?.() === false) return;
    deciding.current = true;
    generation.current++;
    try {
      await api(searchPath('/apply-deck/' + skipped.id + '/undo-skip?version=' + skipped.version, searchId), {method:'POST'});
      setSelected('All');
      setSelectedId(skipped.id);
      setSkipped(undefined);
      await refresh();
    } catch {
      setError('Couldn’t restore this job. Refresh Review to check its status.');
    } finally { deciding.current = false; }
  }
  async function saveDecision(body: object) {
    if (!card || deciding.current) return;
    deciding.current = true;
    generation.current++;
    const action = 'action' in body ? body.action : undefined;
    const advance = action !== 'save' || card.status === 'awaiting_answer';
    const optimistic = (action === 'reject' || action === 'accept') && cards.length > 1 &&
      !('letter' in body && body.letter !== undefined) && !('edits' in body && body.edits && Object.keys(body.edits).length);
    if (optimistic) {
      setAdvancing(card.finder_id);
      setSelectedId(cards[position < cards.length ? position : position - 2].finder_id);
    }
    try {
      const saved = await api<{undo_version?:number}>('/apply-deck/' + card.finder_id + '/decision',
        {method: 'POST', body: JSON.stringify(body)});
      await load(advance ? {position, filter:selected} : undefined);
      if (saved?.undo_version) setSkipped({id:card.finder_id, version:saved.undo_version, company:card.job.company});
      if (action === 'accept') {
        setLastYes(String(card.finder_id));
        refreshLookups();
      }
    } catch (err) {
      if (optimistic) setSelectedId(card.finder_id);
      if (action === 'reject') setError('Couldn’t save your skip. Check your connection and try again.');
      else if (optimistic) setError('Couldn’t confirm approval. Check Review activity before trying again.');
      else throw err;
    } finally {
      setAdvancing(undefined);
      deciding.current = false;
    }
  }
  async function onCleared() {
    setSelected('All');
    setSelectedId(undefined);
    setRetryMessage('');
    setDetail(undefined);
    setPreview(undefined);
    setData(null);
    await refresh();
  }
  async function retryPreparation(items: typeof recoverable) {
    if (queuing) return;
    setQueuing(true);
    setRetryMessage('');
    let queued = 0;
    let failure = '';
    for (const item of items) {
      try {
        await api('/apply-deck/' + item.finder_id + '/retry', {method:'POST'});
        queued++;
      } catch (e) {
        failure = e instanceof Error ? e.message : 'Could not retry preparation.';
      }
    }
    if (!deciding.current) await refresh();
    setRetryMessage(failure ? `Queued ${queued} of ${items.length}. ${failure}` :
      `Queued ${queued} ${queued === 1 ? 'form' : 'forms'} for review.`);
    setQueuing(false);
  }
  if (!data) return <>
    <CommandBar current="Review" searchId={searchId} />
    <main><LoadState subject="applications" error={error} retry={() => {setError(''); void refresh();}} /></main>
  </>;
  return <main className="graphite">
    {recruiterDialog}
    {skipped && <div className="undo-toast" role="status">Skipped {skipped.company}
      <button onClick={undoSkip}>Undo</button>
    </div>}
    <CommandBar current="Review" searchId={searchId} />
      {!!pauses.length && <div className="graphite-pauses">
        {pauses.map(item => <p key={item.id ?? item.finder_id} role="alert">
          <strong>{item.status === 'captcha_pending' ? 'Security check needed' : 'Verification required'} · {item.job.company} · {item.job.title}</strong>
          <span>{followUpStep(item)}</span>
          {item.handoff ? <VerificationAction key={item.handoff.id} item={item}/> : dismiss(item)}
        </p>)}
      </div>}
      {error && (!summary || card) && <p role="alert">{error} <button className="finder-new" onClick={() => setError('')}>Dismiss</button></p>}
      {!!delayed.length && <p className="graphite-pauses retry-notices" role="status">
        The job board limited requests. Retrying {delayed.length} {delayed.length === 1 ? 'form' : 'forms'} automatically.
      </p>}
      {retryMessage && <p className="graphite-pauses retry-notices" role="status">{retryMessage}{' '}
        <button className="finder-new" onClick={() => setRetryMessage('')}>Dismiss</button>
      </p>}
      {!!recoverable.length && <section className="graphite-pauses retry-notices" aria-label="Preparation issues">
        <details open={recoverable.length === 1}>
          <summary>{recoverable.length} {recoverable.length === 1 ? 'form' : 'forms'} couldn’t be prepared
            {limited > 0 && ' · ' + limited + ' blocked by request limits'}
          </summary>
          <p>Retrying refreshes the form for review. Nothing is submitted.</p>
          {recoverable.map(item => <div className="retry-row" key={item.finder_id}>
            <div><strong>{item.job.company} · {item.job.title}</strong>
              <p>{preparationIssue(item)} {item !== lastApproved && companySiteLink(item)}</p></div>
            <button className="finder-new" disabled={queuing} onClick={() => void retryPreparation([item])}>
              Retry
            </button>
            {dismiss(item)}
          </div>)}
        </details>
        {recoverable.length > 1 && <button className="finder-new" disabled={queuing}
          onClick={() => void retryPreparation(recoverable)}>{queuing ? 'Queuing…' : 'Retry all'}</button>}
      </section>}
      <div inert={advancing !== undefined} aria-busy={advancing !== undefined} ref={deckStart} className="graphite-deck">
        {lastApproved && approval && !pauses.includes(lastApproved) && <section className="fill-progress" aria-label="Last approved application">
          <div role="status">
            <strong>{lastApproved.status === 'filling' ? 'Filling the application…' :
              lastApproved.status === 'dry_run_filled' && !lastApproved.missing_labels?.length ? 'Filled, not submitted' : approval.status}</strong>
            <span>{lastApproved.job.company} · {lastApproved.job.title}</span>
            {approval.group === 'Needs attention / manual' && lastApproved.reason && <p>{lastApproved.reason}</p>}
          </div>
          {lastApproved.status === 'needs_you' && card?.finder_id !== lastApproved.finder_id &&
            questions.some(q => q.finder_id === lastApproved.finder_id) &&
            <button className="finder-new" onClick={() => {
              if (deciding.current || card && !canLeave.current?.()) return;
              setSelected('All');
              setSelectedId(lastApproved.finder_id);
            }}>Answer remaining questions</button>}
          {approval.group === 'Needs attention / manual' && companySiteLink(lastApproved)}
          {lastApproved.screenshot ? <a href={accountUrl(lastApproved.screenshot)} target="_blank" rel="noreferrer">
            {approval.group === 'Approved, filled as a dry run (not submitted)' ? 'View filled form' : 'View form screenshot'}</a>
            : approval.group === 'Needs attention / manual' && <Link href="/apply/activity">View next steps</Link>}
          <button className="finder-new" onClick={() => setLastYes(undefined)}>Dismiss</button>
        </section>}
        {requestedRecruiter && latestRecruiter && <RecruiterContacts lookup={latestRecruiter} showJob />}
        <ReviewBar position={position} cards={cards} selected={selected} filter={filter} jump={jump}
          counts={{All:all.length, Ready:prepared, 'Needs you':questions.length}}>
          {!!data.clearable_count && <ClearJobs searchId={searchId} count={data.clearable_count} label="Clear review"
            disabled={searching} onCleared={onCleared}/>}
        </ReviewBar>
        {card ? <ApplyCard key={card.finder_id + '-' + card.version} card={card} live={live} workdayDraft={workdayDraft} saveDecision={saveDecision} refresh={refresh}
          onEngage={() => setSelectedId(card.finder_id)}
          canLeave={canLeave} recruiterControls={recruiterControls}/> :
          summary && error ? <LoadState subject="this application" error retry={refresh} /> :
          summary ? <article className="graphite-card" aria-busy="true">
            <header className="dossier-heading" role="status">
              <div className="g-label">{summary.job.company}</div>
              <h1>{summary.job.title}</h1>
            </header>
            <div className="dossier-placeholder" aria-hidden="true"><i/><i/><i/></div>
          </article> :
          selected !== 'All' ? <section className="graphite-empty"><h1>{selected === 'Ready' ? 'No ready cards.' : 'No open questions.'}</h1>
            <p>Choose All to review the full deck.</p></section> :
          <section className="graphite-empty" role="status">
            <div className="flow-label">{finished && !searching && !preparing ? 'Review complete' : 'Applications'}</div>
            <h1>{preparing ? 'Preparing your applications…' : searching ? 'Finding jobs…' : 'No jobs to review.'}</h1>
            {data && !pauses.length && <p>{preparing || searching ? 'Your first match will appear here automatically.' : data.counts.filling ? 'Approved applications are being filled.'
              : data.weekly && data.weekly.picked >= data.weekly.limit ? 'Weekly limit reached. Preparation resumes Monday.'
              : data.unprepared ? 'Remaining jobs need a confirmed open posting.' : manual ? 'Open application activity to finish applications on the employer’s site.' : 'Start a search to bring new matches here.'}</p>}
            {data && !preparing && !searching && <Link className="primary-button" href={showActivity ? '/apply/activity' : searchPath('/finder?view=applications', searchId)}>
              {showActivity ? 'Open application activity' : 'Find jobs'} →</Link>}
            {data && <DeckSearch deck={data} refresh={refresh} searchId={searchId} searchStarted={run => {
              generation.current++;
              setData(previous => previous && {...previous, finder_run:run});
            }}/>}
          </section>}
        {data && <div className="review-hint">
          <label><input type="checkbox" checked={sound} onChange={event => {
            setSound(event.target.checked);
            localStorage.setItem('review-completion-sound', event.target.checked ? 'on' : 'off');
          }}/> Completion sound</label>
          {workdayDraft && <span>Workday draft only</span>}
          {!manual && !!pipeline.length && <Link href="/apply/activity">Application activity</Link>}
          {manual > 0 && <Link href="/apply/activity">{manual} for manual review ↗</Link>}
        </div>}
        {!requestedRecruiter && latestRecruiter && <RecruiterContacts lookup={latestRecruiter} showJob />}
        {!!receipts.length && <Link className="review-receipts" href="/apply/activity">{receipts.length} awaiting email verification ↗</Link>}
      </div>
  </main>;
}

'use client';
import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { DeckSearch } from './deck-search';
import { ReviewBar, type Filter } from './review-bar';
import { ApplyCard } from './card';
import { ApplicationIntake } from './intake';
import { followUpStep, reviewStack, type Deck, type PipelineItem } from './state';
import '../job-card.css';
import '../finder/finder.css';
import './style.css';
import './graphite.css';

export default function ApplyPage() {
  const [data,setData] = useState<Deck|null>(null);
  const [selectedId, setSelectedId] = useState<number>();
  const [selected, setSelected] = useState<Filter>('All');
  const tools = useRef<HTMLDialogElement>(null);
  const canLeave = useRef<() => boolean>(null);
  const deciding = useRef(false);
  const [error,setError] = useState('');
  const generation = useRef(0);
  const deckStart = useRef<HTMLDivElement>(null);
  const refresh = useCallback(async () => {
    const id = ++generation.current;
    try {
      const snapshot = await api<Deck>('/apply-deck');
      if (id === generation.current) {setData(snapshot); setError('');}
    } catch (e) {if (id === generation.current) setError(e instanceof Error ? e.message : 'Could not load deck.');}
  },[]);
  useEffect(() => {
    setSelectedId(Number(new URLSearchParams(location.search).get('card')) || undefined);
    void refresh();
    const timer = setInterval(() => {if (!deciding.current) void refresh();}, 4000);
    return () => {clearInterval(timer); generation.current++;};
  },[refresh]);
  const pipeline: PipelineItem[] = data?.pipeline ?? data?.cards ?? [];
  const pauses = pipeline.filter(item => ['captcha_pending', 'awaiting_verification'].includes(item.status));
  const receipts = pipeline.filter(item => item.status === 'verification_pending');
  const all = reviewStack(data?.cards ?? []);
  const questions = all.filter(item => item.status === 'needs_you' || item.status === 'awaiting_answer');
  const prepared = all.filter(item => item.status === 'ready').length;
  const waiting = all.filter(item => item.status === 'awaiting_answer').length;
  const cards = selected === 'All' ? all : selected === 'Ready' ? all.filter(item => item.status === 'ready') : questions;
  const card = cards.find(item => item.finder_id === selectedId) ?? cards[0];
  const position = cards.indexOf(card) + 1;
  // Keep the open draft selected when another preparation finishes ahead of it.
  useEffect(() => {if (data) setSelectedId(card?.finder_id);}, [data, card?.finder_id]);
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
      if (card.status === 'awaiting_answer' || !('action' in body) || body.action !== 'save') setSelectedId(undefined);
      await refresh();
    } finally {
      deciding.current = false;
    }
  }
  return <main className="graphite">
    <ReviewBar position={position} total={cards.length} selected={selected} filter={filter}
      counts={{All:all.length, Ready:prepared, 'Missing facts':questions.length}}
      next={cards.length > 1 ? next : undefined} tools={() => tools.current?.showModal()}/>
      {!!pauses.length && <div className="graphite-pauses">
        {pauses.map(item => <p key={item.id ?? item.finder_id} role="alert">
          <strong>{item.status === 'captcha_pending' ? 'CAPTCHA needs you' : 'Verification required'} · {item.job.company} · {item.job.title}</strong>
          <span>{followUpStep(item)}</span>
        </p>)}
      </div>}
      {error && <p role="alert">{error}</p>}
      <div ref={deckStart} className="graphite-deck">
        <i className="graphite-ticks" aria-hidden="true"/>
        {card ? <ApplyCard key={card.finder_id + '-' + card.version} card={card} live={live} workdayDraft={workdayDraft} saveDecision={saveDecision} refresh={refresh}
          canLeave={canLeave}/> :
          selected !== 'All' ? <section className="graphite-empty"><h1>{selected === 'Ready' ? 'No ready cards.' : 'No open questions.'}</h1>
            <p>Choose All to review the full deck.</p></section> :
          <section className="graphite-empty"><h1>{data ? 'No cards to review.' : 'Loading apply deck…'}</h1>
            {data && !pauses.length && <p>{data.counts.preparing || pipeline.some(item => item.status === 'preparing') ? 'Preparing Finder jobs.' : data.counts.filling ? 'Approved applications are being filled.'
              : data.unprepared ? 'Waiting for preparation.' : 'You’re through the review deck.'}</p>}</section>}
        {data && <div className="review-hint">
          <span>{live ? 'Live submission enabled' : workdayDraft ? 'Workday draft only' : 'DRY RUN — submit disabled'}</span>
          {card && <span>N no · Y apply · A answers · M missing fact · J full posting · Esc close</span>}
        </div>}
        {!!receipts.length && <Link className="review-receipts" href="/tracker">{receipts.length} awaiting email verification ↗</Link>}
        {data && !card && <button onClick={() => tools.current?.showModal()}>Search and application setup</button>}
      </div>
    <dialog ref={tools} aria-label="Review tools">
      <button onClick={() => tools.current?.close()}>Close</button>
      <div className="graphite-support"><header className="apply-overview"><h2>Application review</h2>
      <nav aria-label="Finder tools"><Link href="/finder">Finder</Link><Link href="/finder/label">Label jobs</Link></nav>
      {data && <>
        {!live && !workdayDraft && <span>{data.placeholder_files === false ? 'Dry run skips attachments' : 'Dry run uses placeholder attachments'}</span>}
        <p>{prepared} prepared · {data.counts.preparing || 0} preparing · {questions.length} need you · {waiting > 0 && `${waiting} awaiting Workday answers · `}{data.counts.unsupported || 0} unsupported · ${data.cost_usd.toFixed(4)} total</p>
      </>}
    </header>
    {data && <DeckSearch deck={data} refresh={refresh} searchStarted={run => {
      generation.current++;
      setData(previous => previous && {...previous, finder_run:run});
    }}/>}
    <ApplicationIntake/>
      </div>
    </dialog>
  </main>;
}

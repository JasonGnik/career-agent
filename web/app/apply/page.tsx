'use client';
import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { DeckSearch } from './deck-search';
import { ReviewBar } from './review-bar';
import { ApplyCard } from './card';
import { ApplicationIntake } from './intake';
import { ApplicationPipeline } from './pipeline';
import { followUpStep, reviewStack, type Deck, type PipelineItem } from './state';
import '../job-card.css';
import '../finder/finder.css';
import './style.css';
import '@fontsource/ibm-plex-sans/latin-400.css';
import '@fontsource/ibm-plex-sans/latin-500.css';
import '@fontsource/ibm-plex-sans/latin-600.css';
import './graphite.css';

export default function ApplyPage() {
  const [data,setData] = useState<Deck|null>(null);
  const [selectedId, setSelectedId] = useState<number>();
  const [questionsOnly, setQuestionsOnly] = useState(false);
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
    void refresh();
    const timer = setInterval(() => {if (!deciding.current) void refresh();}, 4000);
    return () => {clearInterval(timer); generation.current++;};
  },[refresh]);
  const pipeline: PipelineItem[] = data?.pipeline ?? data?.cards ?? [];
  const captchas = pipeline.filter(item => item.status === 'captcha_pending');
  const all = reviewStack(data?.cards ?? []);
  const questions = all.filter(item => item.status === 'needs_you');
  const prepared = all.filter(item => item.status === 'ready').length;
  const waiting = all.filter(item => item.status === 'awaiting_answer').length;
  const cards = questionsOnly ? questions : all;
  const card = cards.find(item => item.finder_id === selectedId) ?? cards[0];
  const position = cards.indexOf(card) + 1;
  // Keep the open draft selected when another preparation finishes ahead of it.
  useEffect(() => {setSelectedId(card?.finder_id);}, [card?.finder_id]);
  function filter(only:boolean) {
    if (only && card && card.status !== 'needs_you' && !canLeave.current?.()) return;
    setQuestionsOnly(only);
  }
  function openReview(id:number) {
    const target = all.find(entry => entry.finder_id === id);
    if (!target || deciding.current || (card && card !== target && !canLeave.current?.())) return;
    if (target.status !== 'needs_you') setQuestionsOnly(false);
    setSelectedId(id);
    requestAnimationFrame(() => {
      deckStart.current?.querySelector('article')?.focus({preventScroll:true});
      deckStart.current?.parentElement?.scrollIntoView();
    });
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
    <div className={card ? 'graphite-reviewing' : undefined}>
      <ReviewBar loaded={!!data} live={live} workdayDraft={workdayDraft} position={position}
        total={all.length} questions={questions.length} questionsOnly={questionsOnly} filter={filter}/>
      {!!captchas.length && <div className="graphite-captchas">
        {captchas.map(item => <p key={item.id ?? item.finder_id} role="alert">
          <strong>CAPTCHA needs you · {item.job.company} · {item.job.title}</strong>
          <span>{followUpStep(item)}</span>
        </p>)}
      </div>}
      {error && <p role="alert">{error}</p>}
      <div ref={deckStart} className="graphite-deck">
        {card ? <ApplyCard key={card.finder_id + '-' + card.version} card={card} live={live} workdayDraft={workdayDraft} saveDecision={saveDecision} refresh={refresh}
          canLeave={canLeave} next={cards.length > 1 ? () => openReview(cards[position % cards.length].finder_id) : undefined}/> :
          questionsOnly ? <section className="graphite-empty"><h1>No open questions.</h1>
            <p>Choose All to review the full deck.</p></section> :
          <section className="graphite-empty"><h1>{data ? 'No cards to review.' : 'Loading apply deck…'}</h1>
            {data && !captchas.length && <p>{data.counts.preparing ? 'Preparing Finder jobs.' : data.counts.filling ? 'Approved applications are being filled.'
              : data.unprepared ? 'Waiting for preparation.' : 'You’re through the review deck.'}</p>}</section>}
      </div>
    </div>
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
    {data && <ApplicationPipeline items={pipeline} review={openReview} retry={async id => {
      try {await api('/apply-deck/' + id + '/retry', {method: 'POST'}); await refresh();}
      catch (cause) {setError(cause instanceof Error ? cause.message : 'Retry failed.');}
    }}/>}
  </div></main>;
}

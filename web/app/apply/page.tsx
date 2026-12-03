'use client';
import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { ReviewBar } from './review-bar';
import { ApplyCard } from './card';
import { ApplicationIntake } from './intake';
import { ApplicationPipeline } from './pipeline';
import { reviewable, type Deck } from './state';
import '../review/review.css';
import '../finder/finder.css';
import './style.css';
import '@fontsource/ibm-plex-sans/latin-400.css';
import '@fontsource/ibm-plex-sans/latin-500.css';
import '@fontsource/ibm-plex-sans/latin-600.css';
import './graphite.css';

export default function ApplyPage() {
  const [data,setData] = useState<Deck|null>(null);
  const [selectedId, setSelectedId] = useState<number>();
  const [confirmedId, setConfirmedId] = useState<number>();
  const deciding = useRef(false);
  const [error,setError] = useState('');
  const [busy,setBusy] = useState(false);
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
  const cards = data?.cards.filter(reviewable) ?? [];
  const card = cards.find(item => item.finder_id === selectedId) ?? cards[0];
  const live = !!data?.submit_enabled && !card?.offline;
  async function saveDecision(body: object, animate: boolean) {
    if (!card || deciding.current) return;
    deciding.current = true;
    generation.current++; // An earlier poll must not replace the card during feedback.
    try {
      await api('/apply-deck/' + card.finder_id + '/decision', {method: 'POST', body: JSON.stringify(body)});
      if (animate && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        setConfirmedId(card.finder_id);
        // CSS draws the answer line first, then fills this application's segment.
        await new Promise(resolve => window.setTimeout(resolve, 440));
      }
      await refresh();
    } finally {
      setConfirmedId(undefined);
      deciding.current = false;
    }
  }
  return <main className="graphite" data-confirmed={confirmedId != null || undefined}>
    <ReviewBar data={data} currentId={card?.finder_id} confirmedId={confirmedId} live={live}/>
    <div ref={deckStart} />
    {card ? <ApplyCard key={card.finder_id + '-' + card.version} card={card} live={live} saveDecision={saveDecision}
      next={cards.length > 1 ? () => setSelectedId(cards[(cards.indexOf(card) + 1) % cards.length].finder_id) : undefined}/> :
      <section className="graphite-empty"><h1>{data ? 'No cards to review.' : 'Loading apply deck…'}</h1>
        {data && <p>{data.counts.preparing ? 'Preparing Finder jobs.' : data.counts.filling ? 'Approved applications are being filled.'
          : data.unprepared ? 'Prepare the jobs Finder has already found to start reviewing.' : 'You’re through the review deck.'}</p>}</section>}
    <div className="graphite-support"><header className="apply-overview"><h2>Application review</h2>
      <nav aria-label="Career Agent"><Link href="/finder">Finder</Link><Link href="/finder/label">Label jobs</Link><Link href="/tracker">Tracker</Link></nav>
      {data && <>
        {!live && <span>{data.placeholder_files === false ? 'Dry run skips attachments' : 'Dry run uses placeholder attachments'}</span>}
        <p>{data.counts.ready || 0} prepared · {data.counts.preparing || 0} preparing · {data.counts.needs_you || 0} need you · {data.counts.unsupported || 0} unsupported · ${data.cost_usd.toFixed(4)} total</p>
        {data.unprepared > 0 && <button className="rv-approve" disabled={busy} onClick={async () => {
          setBusy(true); try {await api('/apply-deck/prepare',{method:'POST'}); await refresh();}
          catch (e) {setError(e instanceof Error ? e.message : 'Preparation failed.');} finally {setBusy(false);}
        }}>Prepare {data.unprepared} Finder jobs</button>}</>}
    </header>
    {error && <p role="alert">{error}</p>}
    <ApplicationIntake/>
    {data && <ApplicationPipeline items={data.pipeline ?? data.cards} review={id => {
      const position = cards.findIndex(entry => entry.finder_id === id);
      if (position >= 0 && !deciding.current) {
        setSelectedId(id);
        deckStart.current?.scrollIntoView();
      }
    }} retry={async id => {
      try {await api('/apply-deck/' + id + '/retry', {method: 'POST'}); await refresh();}
      catch (cause) {setError(cause instanceof Error ? cause.message : 'Retry failed.');}
    }}/>}
  </div></main>;
}

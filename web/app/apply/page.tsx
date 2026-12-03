'use client';
import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { TopBar } from '../shell';
import { ApplyCard } from './card';
import { reviewable, type Deck } from './state';
import '../review/review.css';
import '../finder/finder.css';
import './style.css';

export default function ApplyPage() {
  const [data,setData] = useState<Deck|null>(null);
  const [index,setIndex] = useState(0);
  const [error,setError] = useState('');
  const [busy,setBusy] = useState(false);
  const generation = useRef(0);
  const refresh = useCallback(async () => {
    const id = ++generation.current;
    try {
      const snapshot = await api<Deck>('/apply-deck');
      if (id === generation.current) {setData(snapshot); setError('');}
    } catch (e) {if (id === generation.current) setError(e instanceof Error ? e.message : 'Could not load deck.');}
  },[]);
  useEffect(() => {
    void refresh();
    const timer = setInterval(() => void refresh(), 4000);
    return () => {clearInterval(timer); generation.current++;};
  },[refresh]);
  const cards = data?.cards.filter(reviewable).sort((a,b) => a.finder_id - b.finder_id) ?? [];
  const card = cards[index % (cards.length || 1)];
  const live = !!data?.submit_enabled && card?.job.ats !== 'workday';
  const finished = data?.cards.filter(c => !reviewable(c) && c.status !== 'preparing') ?? [];
  return <><TopBar context={<nav className="home-nav"><Link href="/finder">Finder</Link><Link href="/finder/label">Label jobs</Link><Link href="/tracker">Tracker</Link></nav>}/>
    <main className="rv-stage apply-stage"><header className="apply-overview"><p className="rv-kicker">Apply deck</p>
      {data && <><strong className="rv-flag">{live ? 'Live submission enabled' : 'DRY RUN — submit disabled'}</strong>
        {!live && <span>{data.placeholder_files === false ? 'Dry run skips attachments' : 'Dry run uses placeholder attachments'}</span>}
        <p>{data.counts.ready || 0} prepared · {data.counts.preparing || 0} preparing · {data.counts.needs_you || 0} need you · {data.counts.unsupported || 0} unsupported · ${data.cost_usd.toFixed(4)} total</p>
        {data.unprepared > 0 && <button className="rv-approve" disabled={busy} onClick={async () => {
          setBusy(true); try {await api('/apply-deck/prepare',{method:'POST'}); await refresh();}
          catch (e) {setError(e instanceof Error ? e.message : 'Preparation failed.');} finally {setBusy(false);}
        }}>Prepare {data.unprepared}</button>}</>}
    </header>
    {error && <p role="alert">{error}</p>}
    {card ? <ApplyCard key={card.finder_id + '-' + card.version} card={card} refresh={refresh} live={live}
      next={cards.length > 1 ? () => setIndex(i => i + 1) : undefined}/> :
      <section className="rv-card"><h1>{data ? 'No cards to review.' : 'Loading apply deck…'}</h1>
        {data && <p>{data.counts.preparing ? 'Preparing your saved jobs.' : 'Choose Yes on a Finder job to prepare its application.'}</p>}</section>}
    {finished.length > 0 && <section className="apply-overview"><h2>Recent decisions</h2>{finished.slice(0,25).map(c =>
      <details key={c.finder_id}><summary>{c.job.company} · {c.job.title} · {c.status === 'dry_run_filled' ? 'Filled, not submitted (dry run)' : c.status.replaceAll('_',' ')}</summary>
        <p>{c.reason}</p>{c.status === 'needs_manual' && <p>
          <a href={c.job.employer_url || c.job.url} target="_blank" rel="noreferrer">Open employer posting</a>
          {!c.accepted_at && <button className="finder-new" onClick={async () => {
            try {await api('/apply-deck/' + c.finder_id + '/retry',{method:'POST'}); await refresh();}
            catch (e) {setError(e instanceof Error ? e.message : 'Retry failed.');}
          }}>Retry preparation</button>}</p>}
        {c.screenshot && <a href={'/api' + c.screenshot} target="_blank" rel="noreferrer">View screenshot</a>}
        {c.readback?.map(f => <p key={f.id}>{f.label} · {f.status} · {Array.isArray(f.value) ? f.value.join(', ') : f.value}</p>)}</details>)}</section>}
  </main></>;
}

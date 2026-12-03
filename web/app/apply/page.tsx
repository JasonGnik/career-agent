'use client';
import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { TopBar } from '../shell';
import { ApplyCard } from './card';
import { needsFollowUp, reviewable, type Deck } from './state';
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
  const cards = data?.cards.filter(reviewable) ?? [];
  const card = cards[index % (cards.length || 1)];
  const live = !!data?.submit_enabled && !card?.offline;
  const followUp = data?.cards.filter(needsFollowUp) ?? [];
  const finished = data?.cards.filter(c => ['dry_run_filled', 'submitted', 'rejected_by_user'].includes(c.status)
    && !needsFollowUp(c)) ?? [];
  return <><TopBar context={<nav className="home-nav"><Link href="/finder">Finder</Link><Link href="/finder/label">Label jobs</Link><Link href="/tracker">Tracker</Link></nav>}/>
    <main className="rv-stage apply-stage"><header className="apply-overview"><p className="rv-kicker">Application review</p>
      {data && <><strong className="rv-flag">{live ? 'Live submission enabled' : 'DRY RUN — submit disabled'}</strong>
        {!live && <span>{data.placeholder_files === false ? 'Dry run skips attachments' : 'Dry run uses placeholder attachments'}</span>}
        <p>{data.counts.ready || 0} prepared · {data.counts.preparing || 0} preparing · {data.counts.needs_you || 0} need you · {data.counts.unsupported || 0} unsupported · ${data.cost_usd.toFixed(4)} total</p>
        {data.unprepared > 0 && <button className="rv-approve" disabled={busy} onClick={async () => {
          setBusy(true); try {await api('/apply-deck/prepare',{method:'POST'}); await refresh();}
          catch (e) {setError(e instanceof Error ? e.message : 'Preparation failed.');} finally {setBusy(false);}
        }}>Prepare {data.unprepared} Finder jobs</button>}</>}
    </header>
    {error && <p role="alert">{error}</p>}
    {card ? <ApplyCard key={card.finder_id + '-' + card.version} card={card} refresh={refresh} live={live}
      next={cards.length > 1 ? () => setIndex(i => i + 1) : undefined}/> :
      <section className="rv-card"><h1>{data ? 'No cards to review.' : 'Loading apply deck…'}</h1>
        {data && <p>{data.counts.preparing ? 'Preparing Finder jobs.' : data.counts.filling ? 'Approved applications are being filled.'
          : data.unprepared ? 'Prepare the jobs Finder has already found to start reviewing.' : 'You’re through the review deck.'}</p>}</section>}
    {!card && followUp.length > 0 && <section className="apply-overview" aria-label="Applications needing attention">
      <h2>Applications needing attention</h2>
      {followUp.map(c => <details key={c.finder_id}>
        <summary>{c.job.company} · {c.job.title} · {c.job.ats === 'workday' ? 'needs manual' : c.status.replaceAll('_',' ')}</summary>
        <p>{c.reason || (c.job.ats === 'workday' ? 'Open the employer form to review the account and remaining questions.' : 'Review the remaining fields.')}</p>
        {!!c.missing_labels?.length && <><h3>Missing required answers</h3>
          <ul>{c.missing_labels.map((group, i) => <li key={i}>{group.join(' or ')}</li>)}</ul></>}
        <p><a href={c.job.employer_url || c.job.url} target="_blank" rel="noreferrer">Open employer posting</a></p>
        {c.status === 'needs_manual' && !c.accepted_at && <button className="finder-new" onClick={async () => {
          try {await api('/apply-deck/' + c.finder_id + '/retry',{method:'POST'}); await refresh();}
          catch (e) {setError(e instanceof Error ? e.message : 'Retry failed.');}
        }}>Retry preparation</button>}
        {c.screenshot && <p><a href={'/api' + c.screenshot} target="_blank" rel="noreferrer">View screenshot</a></p>}
        {c.readback?.map(f => <p key={f.id}>{f.label} · {f.status} · {Array.isArray(f.value) ? f.value.join(', ') : f.value}</p>)}
      </details>)}
    </section>}
    {finished.length > 0 && <section className="apply-overview"><h2>Recent decisions</h2>{finished.slice(0,25).map(c =>
      <details key={c.finder_id}><summary>{c.job.company} · {c.job.title} · {c.status === 'dry_run_filled' ? 'Filled, not submitted (dry run)' : c.status.replaceAll('_',' ')}</summary>
        <p>{c.reason}</p>
        {c.screenshot && <a href={'/api' + c.screenshot} target="_blank" rel="noreferrer">View screenshot</a>}
        {c.readback?.map(f => <p key={f.id}>{f.label} · {f.status} · {Array.isArray(f.value) ? f.value.join(', ') : f.value}</p>)}</details>)}</section>}
  </main></>;
}

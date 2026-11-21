'use client';

import Link from 'next/link';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { approveReview, loadQueueItem, loadReviewQueue, type QueueEntry, type QueueItem } from '../api';
import { DoneScreen } from '../done/screen';
import { TopBar } from '../shell';
import { FeedbackContext, PacketVersions, usePacketFeedback } from './line-editor';
import { PacketSection, StretchEvidence } from './packet-sections';
import { deriveReviewStatus, labels, sections, type Section } from './status';
import { fitSummary } from './summary';
import './review.css';

function ReviewCard({ item, counter, advance, reload }: {
  item: QueueItem; counter: string; advance: (confirmed: boolean) => void; reload: () => void;
}) {
  const { job } = item;
  const [phase, setPhase] = useState<'idle' | 'sending' | 'leaving' | 'error' | 'followup'>('idle');
  const editor = usePacketFeedback(item.packet, phase !== 'idle' || !!item.attemptStatus);
  const { packet } = editor;
  const review = packet.draft_version === item.packet.draft_version ? item.review : null;
  const status = useMemo(() => deriveReviewStatus(packet), [packet]);
  const [open, setOpen] = useState<Section | null>(status.focus);
  const focusedPill = useRef<Section>(status.focus || 'resume');
  const pillRefs = useRef<Partial<Record<Section, HTMLButtonElement | null>>>({});
  const [message, setMessage] = useState('');
  // Keyboard and pointer events can arrive before React paints the disabled button.
  const action = useRef<'ready' | 'busy' | 'blocked'>('ready');
  const mounted = useRef(true);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; clearTimeout(timer.current); };
  }, []);

  const canApprove = review !== null && phase === 'idle' && !editor.target && !editor.pending;
  const warning = item.attemptStatus
    ? item.attemptStatus === 'verification_pending' ? 'Complete verification on the employer form.' :
      'An approval attempt is on record. Check the employer response.'
    : !review ? 'Preview only. Prepare the employer form with this packet to enable approval.' : null;
  const busy = editor.pending || phase === 'sending' || phase === 'leaving';
  const approve = useCallback(async () => {
    if (!canApprove || action.current !== 'ready') return;
    action.current = 'busy';
    setPhase('sending');
    try {
      const result = await approveReview(review);
      if (!mounted.current) return;
      if (result.status !== 'submitted' || result.submitted !== true) {
        action.current = 'blocked';
        setMessage(result.reason || 'The employer has not confirmed this application. Check the employer response.');
        setPhase('followup');
        return;
      }
      setPhase('leaving');
      const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      timer.current = setTimeout(() => advance(true), reduced ? 0 : 200);
    } catch (error) {
      if (!mounted.current) return;
      action.current = 'blocked';
      setMessage(error instanceof Error ? error.message : 'Unable to confirm the approval.');
      setPhase('error');
    }
  }, [advance, canApprove, review]);

  const skip = useCallback(() => {
    if (action.current === 'busy') return;
    action.current = 'busy';
    advance(false);
  }, [advance]);
  const select = useCallback((section: Section) => {
    setOpen(section);
    pillRefs.current[section]?.focus({ preventScroll: true });
  }, []);
  const edit = useCallback(() => select(focusedPill.current), [select]);
  useEffect(() => {
    function keydown(event: KeyboardEvent) {
      if (event.defaultPrevented || event.repeat || event.isComposing || event.metaKey || event.ctrlKey || event.altKey ||
        (event.shiftKey && event.key.length !== 1) || (event.target instanceof HTMLElement &&
        (event.target.isContentEditable || event.target.closest('input,select,textarea,[role="textbox"]')))) return;
      if (busy || editor.target || action.current === 'busy') return;
      switch (event.key.toLowerCase()) {
        case 'a': event.preventDefault(); void approve(); break;
        case 'e': event.preventDefault(); edit(); break;
        case 's': event.preventDefault(); skip(); break;
        case 'escape':
          if (open) { event.preventDefault(); pillRefs.current[open]?.focus({ preventScroll: true }); setOpen(null); }
          break;
        case 'arrowleft':
        case 'arrowright': {
          event.preventDefault();
          const focused = sections.find(section => pillRefs.current[section] === event.target);
          const current = focused || open;
          const step = event.key === 'ArrowRight' ? 1 : -1;
          const index = current ? (sections.indexOf(current) + step + sections.length) % sections.length : step === 1 ? 0 : sections.length - 1;
          select(sections[index]);
          break;
        }
      }
    }
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [approve, busy, edit, editor.target, open, select, skip]);

  const criteria = packet.criteria;
  const why = job?.judgment?.reason || job?.fit?.reasons?.[0] || job?.reason || (criteria.total ?
    criteria.met + ' of your ' + criteria.total + ' criteria matched this posting.' : 'This packet is ready to inspect.');
  const feedback = editor.pending ? 'Checking revision…' : editor.error || message || warning;
  return <FeedbackContext.Provider value={editor}>
    <article className={'rv-card' + (phase === 'leaving' ? ' rv-leaving' : '')} aria-labelledby="review-title" aria-busy={busy}>
      <header className="rv-intro">
        <div><p className="rv-kicker">{[packet.job.company, job?.location || packet.form?.locations.join(' / ')].filter(Boolean).join(' · ')}</p>
          <h1 id="review-title">{packet.job.title}</h1></div>
        <span className="rv-fit" title={job?.judgment ? 'Model relevance score ' + job.judgment.score + ' of 3' : 'Saved fit assessment'}>{fitSummary(packet, job?.fit, job?.fit_tier)}</span>
      </header>
      <p className="rv-why" title={why}>{why}</p>
      {job?.fit_tier === 'stretch' && <StretchEvidence job={job} packet={packet} />}
      {status.flag && <p className="rv-flag"><span aria-hidden>!</span>{status.flag}</p>}
      <div className="rv-pills" role="group" aria-label="Packet sections" aria-description="Use left and right arrows to inspect sections. Escape closes a section.">
        {sections.map(section => <button key={section} id={'pill-' + section} ref={el => { pillRefs.current[section] = el; }}
          aria-expanded={open === section} aria-controls="packet-section"
          title={section === packet.review_focus ? packet.review_focus_reason : undefined}
          aria-description={status.needsReview[section] ? 'May need review' : 'Looks good'}
          disabled={busy} onFocus={() => { focusedPill.current = section; }} onClick={() => { editor.close(); setOpen(open === section ? null : section); }}>
          <span aria-hidden className={'rv-dot' + (status.needsReview[section] ? ' rv-yellow' : '')} />{labels[section]}
        </button>)}
      </div>
      <div className="rv-dot-legend"><span><i className="rv-dot" />Looks good</span><span><i className="rv-dot rv-yellow" />May need review</span>
        {!status.focus && canApprove && <b>All clear, press A</b>}
      </div>
      <section id="packet-section" aria-labelledby={open ? 'pill-' + open : undefined} hidden={!open}>
        {open && <PacketSection key={open} section={open} packet={packet} review={review} job={job} flagged={status.flaggedAnswers} />}
      </section>
      <PacketVersions />
      {(feedback || editor.announcement) && <div className="rv-message" role={phase === 'error' || editor.error ? 'alert' : 'status'}>
        {editor.announcement && <p>{editor.announcement}</p>}{feedback}
        {(phase === 'error' || editor.error) && <button onClick={reload}>Reload queue</button>}</div>}
      <footer className="rv-footer">
        <div className="rv-actions">
          <button className="rv-approve" aria-keyshortcuts="A" disabled={!canApprove} onClick={approve}>{phase === 'sending' ? 'Approving…' : 'Approve'} <kbd aria-hidden>A</kbd></button>
          <button className="rv-edit" aria-keyshortcuts="E" disabled={busy} onClick={edit}>Edit <kbd aria-hidden>E</kbd></button>
          <button className="rv-skip" aria-keyshortcuts="S" disabled={busy} onClick={skip}>Skip <kbd aria-hidden>S</kbd></button>
        </div>
        <strong className="rv-counter">{counter}</strong>
      </footer>
    </article>
    <aside className="rv-shortcuts" aria-label="Keyboard shortcuts">
      <ul>{[['A', 'Approve'], ['E', 'Edit'], ['S', 'Skip']].map(([key, action]) => <li key={key}><kbd>{key}</kbd>{action}</li>)}</ul>
      <p>Approval sends this application.</p>
    </aside>
  </FeedbackContext.Provider>;
}

function CurrentPacket({ entry, counter, advance, reload }: {
  entry: QueueEntry; counter: string; advance: (sent: boolean) => void; reload: () => void;
}) {
  const [item, setItem] = useState<QueueItem | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const abort = new AbortController();
    loadQueueItem(entry, abort.signal).then(result => {
      if (!abort.signal.aborted) setItem(result);
    }).catch(cause => {
      if (!abort.signal.aborted) setError(cause instanceof Error ? cause.message : 'Could not read this packet.');
    });
    return () => abort.abort();
  }, [entry]);
  if (error) return <div className="rv-empty"><h1>Packet unavailable.</h1><p role="alert">{error}</p>
    <button onClick={reload}>Reload queue</button> <button onClick={() => advance(false)}>Skip this packet</button>
  </div>;
  return item ? <ReviewCard item={item} counter={counter} advance={advance} reload={reload} /> : <p role="status">Loading packet {counter}…</p>;
}

export default function ReviewPage() {
  const [items, setItems] = useState<QueueEntry[] | null>(null);
  const [index, setIndex] = useState(0);
  const [confirmed, setConfirmed] = useState(0);
  const [skipped, setSkipped] = useState(0);
  const [error, setError] = useState('');
  const [load, setLoad] = useState(0);
  const reload = useCallback(() => { setItems(null); setError(''); setLoad(n => n + 1); }, []);
  useEffect(() => {
    const abort = new AbortController();
    loadReviewQueue(abort.signal).then(queue => {
      if (!abort.signal.aborted) { setItems(queue); setIndex(0); setSkipped(0); }
    }).catch(e => {
      if (!abort.signal.aborted) setError(e instanceof Error ? e.message : 'Unable to load review packets.');
    });
    return () => abort.abort();
  }, [load]);
  const advance = useCallback((sent: boolean) => {
    if (sent) setConfirmed(n => n + 1);
    else setSkipped(n => n + 1);
    if (sent && index + 1 === items?.length && skipped === 0) reload();
    else setIndex(n => n + 1);
    window.scrollTo(0, 0);
  }, [index, items, skipped, reload]);
  const item = items?.[index];
  if (items && !item && !skipped) return <DoneScreen count={confirmed} />;
  const counter = items && item ? (index + 1) + ' of ' + items.length : '';
  return <>
    <TopBar context={<span aria-live="polite">Review{counter ? '  ·  ' + counter : ''}</span>} />
    <main className="rv-stage">
      {item ? <CurrentPacket key={item.head.job_id} entry={item} counter={counter} advance={advance} reload={reload} /> :
        error ? <div className="rv-empty"><h1>Queue unavailable.</h1><p role="alert">{error}</p><button onClick={reload}>Try again</button></div> :
        items ? <div className="rv-empty"><h1>Saved for later.</h1><p>{skipped} {skipped === 1 ? 'packet is' : 'packets are'} still waiting for review.</p>
          <button onClick={reload}>Revisit queue</button><Link href="/tracker">View tracker</Link></div> : <p role="status">Loading your review queue…</p>}
    </main>
  </>;
}

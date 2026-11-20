'use client';
import { useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { CheckCircle2, Flag, MessageSquare, Sparkles } from 'lucide-react';
import type { Job } from './types';

export type JobFit = {
  label: 'strong_match' | 'stretch' | 'poor_fit' | 'needs_review' | string;
  reasons: string[];
  version?: string;
  evidence?: unknown;
};
export type FeedbackRecord = { decision: string; reason?: string; reason_code?: string; remember?: boolean };
export type LearningReview = {
  id: string; job_id?: string; job_title?: string; company?: string; updated_at?: string; origin?: string; status?: string; message?: string;
  findings?: (string | { message?: string; reason?: string; rule?: string; code?: string; severity?: string })[];
  proposed_skill?: string | null; proposal?: string; created_at?: string;
};
const fitLabels: Record<string, string> = { strong_match: 'Strong match', stretch: 'Stretch', poor_fit: 'Poor fit', needs_review: 'Needs review' };

export function JobMatch({ fit, compact = false }: { fit?: JobFit | null; compact?: boolean }) {
  if (!fit) return null;
  return <div className={`job-fit ${compact ? 'compact' : ''}`}>
    <span className={`fit-pill fit-${fit.label}`}><span aria-hidden="true">{fit.label === 'strong_match' ? '✓' : fit.label === 'stretch' ? '↗' : fit.label === 'poor_fit' ? '−' : '?'}</span>{fitLabels[fit.label] || 'Needs review'}</span>
    {!compact && <><ul>{fit.reasons.map((reason, i) => <li key={i}>{reason}</li>)}</ul><small>Fit assessment · separate from source verification</small></>}
  </div>;
}

export function JobFeedback({ job, feedback, busy, onSave }: { job: Job; feedback?: FeedbackRecord; busy: boolean; onSave: (body: unknown) => Promise<boolean> }) {
  const [decision, setDecision] = useState(feedback?.decision || 'comment');
  const [reasonCode, setReasonCode] = useState(feedback?.reason_code || 'none');
  const [reason, setReason] = useState(feedback?.reason || '');
  const [remember, setRemember] = useState(feedback?.remember ?? true);
  const [dirty, setDirty] = useState(false);
  const [saved, setSaved] = useState(false);
  const choose = (value: string) => { setDecision(value); setDirty(true); setSaved(false); };
  return <section className="job-feedback" aria-label={`Feedback on ${job.title}`}>
    <div className="feedback-heading"><MessageSquare size={18} /><h3>How does this job look?</h3></div>
    <p className="muted">Your feedback helps the next search understand what works for you.</p>
    <div className="feedback-options" role="group" aria-label="Your match rating">
      {(['strong_match', 'stretch', 'poor_fit'] as const).map(value => <button type="button" key={value} disabled={busy} aria-pressed={decision === value} className={decision === value ? 'selected' : ''} onClick={() => choose(value)}>{fitLabels[value]}</button>)}
    </div>
    <form onSubmit={async e => { e.preventDefault(); const ok = await onSave({ decision, reason_code: reasonCode, reason: reason.trim(), remember }); if (ok) { setDirty(false); setSaved(true); } }}>
      <label>What stands out?<select disabled={busy} value={reasonCode} onChange={e => { setReasonCode(e.target.value); setDirty(true); setSaved(false); }}><option value="none">Choose a reason (optional)</option><option value="too_senior">Too much experience required</option><option value="wrong_role">Different type of work</option><option value="location">Location or work setup</option><option value="pay">Pay</option><option value="other">Something else</option></select></label>
      <label>A little more detail <span className="optional-label">Optional</span><textarea value={reason} disabled={busy} maxLength={1000} rows={3} placeholder="For example: the work sounds good, but 10 years of experience is too much." onChange={e => { setReason(e.target.value); setDirty(true); setSaved(false); }} /></label>
      <label className="feedback-remember"><input type="checkbox" disabled={busy} checked={remember} onChange={e => { setRemember(e.target.checked); setDirty(true); setSaved(false); }} /><span>Use this feedback in future searches<small>Keep the context of this job. It won’t silently change your dealbreakers.</small></span></label>
      <div className="button-row"><Button className="button" label="Save feedback" type="submit" variant="secondary" isDisabled={busy || !dirty || (decision === 'comment' && !reason.trim() && reasonCode === 'none')} />{saved && <span role="status" className="feedback-saved"><CheckCircle2 size={15} />Feedback saved</span>}</div>
    </form>
    {feedback && !dirty && !saved && <p className="feedback-previous">Saved feedback: {fitLabels[feedback.decision] || 'Comment'}{feedback.reason ? ` · ${feedback.reason}` : ''}</p>}
  </section>;
}

export function LearningPanel({ reviews }: { reviews: LearningReview[] }) {
  return <section className="panel learning-panel" aria-label="Feedback and learning">
    <div className="feedback-heading"><Sparkles size={19} /><h2>What the search is learning</h2></div>
    <p className="muted">User feedback can inform future matches. Automatic findings identify problems to investigate; they are not new facts about you.</p>
    {reviews.length ? <div className="learning-list">{[...reviews].sort((a,b) => (b.updated_at || b.created_at || '').localeCompare(a.updated_at || a.created_at || '')).filter((r,i,all) => !r.job_id || all.findIndex(a => a.job_id === r.job_id) === i).slice(0, 20).map(review => <article className="learning-item" key={review.id}>
      <div>{review.job_title && <strong>{review.company} · {review.job_title}</strong>}</div><div className="learning-meta"><span><Flag size={13} />{review.origin === 'user' || review.origin === 'user_feedback' ? 'Your feedback' : 'Automatic evaluation'}</span><span>{(review.status || 'recorded').replaceAll('_', ' ')}</span></div>
      {review.message && <p>{review.message}</p>}
      {!!review.findings?.length && <ul>{review.findings.map((finding, i) => <li key={i}>{typeof finding === 'string' ? finding : finding.message || finding.reason || finding.rule || finding.code || 'Finding recorded'}</li>)}</ul>}
      {(review.proposed_skill || review.proposal) && <div className="learning-proposal"><strong>Proposed improvement · not active</strong><p>{review.proposed_skill || review.proposal}</p><small>Evaluate against saved examples before changing shared instructions.</small></div>}
    </article>)}</div> : <p className="quiet-empty">Feedback and evaluation findings will appear here as you review jobs.</p>}
  </section>;
}

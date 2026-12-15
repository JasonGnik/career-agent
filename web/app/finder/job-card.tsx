import { Button } from '@ui-sdk/react/button';
import { useEffect, useState, type ReactNode } from 'react';
import { ArrowUpRight, Check } from 'lucide-react';
import { SkipReason } from '../skip-reason';
import { levelLabel } from '../posting-level';
import type { FinderJob } from '../types';

export type Decision = 'yes' | 'no';

export function JobCard({ job, counter, busy, error, onDecide, children, mode = 'review' }: {
  children?: ReactNode; job: FinderJob; counter: string; busy: boolean; error: string;
  onDecide: (label: Decision, note?: string) => void; mode?: 'review' | 'label';
}) {
  const labeling = mode === 'label';

  const [skipping, setSkipping] = useState(false);
  useEffect(() => {
    if (busy || skipping) return;
    function keydown(e: KeyboardEvent) {
      if (e.repeat || e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || e.isComposing ||
          (e.target instanceof HTMLElement && (e.target.isContentEditable || e.target.closest('textarea,input,select')))) return;
      const key = e.key.toLowerCase();
      if (key === 'y' || key === 'n') { e.preventDefault(); onDecide(key === 'y' ? 'yes' : 'no'); }
      if (key === 's' && !labeling) { e.preventDefault(); setSkipping(true); }
    }
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [busy, skipping, labeling, onDecide]);

  const posted = job.posted_at ? new Date(job.posted_at) : null;
  const location = [job.location, job.remote_status && job.remote_status !== 'unknown' &&
    !job.location.toLowerCase().includes(job.remote_status.toLowerCase()) ? job.remote_status : null].filter(Boolean).join(' / ');
  const employment: Record<string, string> = { FullTime: 'Full-time', PartTime: 'Part-time' };
  const ats = job.ats && (['greenhouse','ashby','lever','workday'].includes(job.ats) ? job.ats : 'Apply manually: ' + job.ats);
  const snapshot = labeling ? job.snapshot : undefined;
  const pay = snapshot?.pay || (!labeling && job.salary) || null;
  const chips = [ats, job.employment_type && (employment[job.employment_type] || job.employment_type), pay, location, posted && Number.isFinite(+posted)
    ? 'Posted ' + posted.toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' }) : null].filter(Boolean);
  const reason = job.match_reason || job.rank_reason;
  const checks = job.criteria_checks ?? [];
  return <><article data-career-screen className="rv-card" aria-labelledby="finder-job-title" aria-busy={busy}>
    <header className="rv-intro"><div><p className="rv-kicker">{[job.company, location].filter(Boolean).join(' · ')}</p>
      <h1 id="finder-job-title">{job.title}</h1></div>
      {!labeling && job.overall != null && <span className="rv-fit">Match {job.overall}/100</span>}</header>
    <p className="finder-muted">{levelLabel(job.posting_level)}</p>
    {!labeling && reason && <p className="rv-why">{reason}</p>}
    {labeling && snapshot && <Snapshot snapshot={snapshot} />}
    {!labeling && !!job.matched_criteria?.length && <ul aria-label="Matched criteria" className="rv-job-tags">
      {job.matched_criteria.map(item => <li key={item}>{item}</li>)}
    </ul>}
    <section className="rv-job" aria-label="Employer posting"><div className="rv-panel-head">
      <h2 className="rv-kicker">Job details</h2><a href={job.employer_url || job.url} target="_blank" rel="noopener noreferrer">
        Open the posting <ArrowUpRight size={14} aria-hidden /></a></div>
      {job.company_token === job.company && <p className="finder-muted">Employer listed by board identifier.</p>}
      {!labeling && job.eligibility_unverified && <p className="rv-flag">Eligibility unverified</p>}
      {job.posting_flag && <p className="rv-flag">This posting contains unusual instructions</p>}
      <ul className="rv-job-tags">{chips.map((chip,i) => <li key={i}>{chip}</li>)}</ul></section>
    {!labeling && !job.match_reason && <section aria-label="Criteria checklist"><div className="rv-panel-head rv-criteria-heading"><h2 className="rv-kicker">Matches your criteria</h2>
      {checks.length > 0 && <strong>{checks.filter(c => c.met === true).length} of {checks.length}</strong>}</div>
      {checks.length ? <ul className="rv-criteria">{checks.map((c,i) => {
        const state = c.met === null ? 'unknown' : c.met ? 'met' : 'miss';
        return <li key={i} title={c.source === 'model' ? 'Model judgment' : 'Checked against the posting'}>
          <span className={'rv-result rv-' + state} aria-label={state}>{c.met === null ? '?' : c.met ? <Check size={12} /> : '!'}</span>
          <div><b>{c.criterion}</b><span> · {c.note}</span></div></li>;
      })}</ul> : <p className="finder-muted">This saved job has no recorded checklist.</p>}
    </section>}
    {children}
    {labeling && <p className="label-apply-note">Yes records a label. It does not start an application.</p>}
    {error && <p className="rv-message" role="alert">{error}</p>}
    <footer className="rv-footer">{skipping ?
      <SkipReason busy={busy} onCancel={() => setSkipping(false)} onSave={note => onDecide('no', note)} /> :
      <div className="rv-actions">
        <Button type="button" className="rv-approve" aria-keyshortcuts="Y" disabled={busy} onClick={() => onDecide('yes')}>Yes <kbd aria-hidden>Y</kbd></Button>
        <Button type="button" className="rv-skip" aria-keyshortcuts="N" disabled={busy} onClick={() => onDecide('no')}>No <kbd aria-hidden>N</kbd></Button>
        {!labeling && <Button type="button" className="rv-skip" aria-keyshortcuts="S" disabled={busy} onClick={() => setSkipping(true)}>
          Skip with reason <kbd aria-hidden>S</kbd></Button>}
      </div>}
      <strong className="rv-counter" role="status">{counter}</strong></footer></article>
    {!skipping && <aside className="rv-shortcuts" aria-label="Keyboard shortcuts"><ul><li><kbd>Y</kbd> Yes</li>
      <li><kbd>N</kbd> No</li>{!labeling && <li><kbd>S</kbd> Skip with reason</li>}</ul></aside>}</>;
}


export function Snapshot({ snapshot }: { snapshot: NonNullable<FinderJob['snapshot']> }) {
  const rows: { label: string; value: string | string[] | null | undefined }[] = [
    { label: 'About the company', value: snapshot.company_about },
    { label: 'Pay', value: snapshot.pay_note ? snapshot.pay + ' · ' + snapshot.pay_note : snapshot.pay },
    { label: 'Experience required', value: snapshot.experience },
    { label: 'What the job does', value: snapshot.duties },
    { label: 'Requirements', value: snapshot.required },
    { label: 'Preferred', value: snapshot.preferred },
    { label: 'Education', value: snapshot.education },
  ];
  return <section className="label-snapshot" aria-label="Posting snapshot">
    {rows.map(row => {
      const items = Array.isArray(row.value) ? row.value : (row.value ? [row.value] : []);
      if (!items.length) return null;
      return <div key={row.label} className="label-snapshot-block">
        <h2>{row.label}</h2>
        {items.length === 1 && !Array.isArray(row.value) ? <p>{items[0]}</p> : <ul>{items.map(item => <li key={item}>{item}</li>)}</ul>}
      </div>;
    })}
  </section>;
}

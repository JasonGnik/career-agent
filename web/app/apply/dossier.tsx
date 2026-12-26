import { useId, useRef, useState, type ReactNode } from 'react';
import { Check } from 'lucide-react';
import { levelLabel } from '../posting-level';
import type { Skill } from '../types';
import type { Card } from './state';

function Detail({children, detail, className}: {children: ReactNode; detail: ReactNode; className?: string}) {
  const id = useId();
  const tooltip = useRef<HTMLSpanElement>(null);
  function show() {
    const tip = tooltip.current!;
    const anchor = tip.parentElement!.getBoundingClientRect();
    tip.showPopover();
    const margin = 10;
    tip.style.maxHeight = 'none';
    const above = anchor.top >= tip.offsetHeight + 2 * margin || anchor.top > innerHeight - anchor.bottom;
    tip.style.maxHeight = (above ? anchor.top : innerHeight - anchor.bottom) - 2 * margin + 'px';
    tip.style.top = (above ? anchor.top - tip.offsetHeight - margin : anchor.bottom + margin) + 'px';
    tip.style.left = Math.max(margin, Math.min(anchor.left, innerWidth - tip.offsetWidth - margin)) + 'px';
  }
  function hide() { tooltip.current?.hidePopover(); }
  return <span className={className} tabIndex={0} aria-describedby={id}
    onMouseEnter={show} onMouseLeave={hide} onFocus={show} onBlur={hide}>
    {children}
    <span ref={tooltip} id={id} role="tooltip" popover="hint" className="dossier-tooltip">{detail}</span>
  </span>;
}

function posted(date?: string) {
  if (!date || !Number.isFinite(Date.parse(date))) return;
  const days = Math.floor(Date.now() / 86400000) - Math.floor(Date.parse(date) / 86400000);
  if (days < 0) return;
  return days > 0 ? 'Posted ' + days + 'd ago' : 'Posted today';
}

export function DossierHeader({job}: {job: Card['job']}) {
  const score = job.overall ?? job.score;
  const mode = job.snapshot?.work_arrangement || (job.remote_status !== 'unknown' && job.remote_status);
  const age = posted(job.posted_at);
  const estimate = job.pay_estimate;
  const gaps = job.required_skills?.filter(s => s.status === 'gap').slice(0, 2).map(s => s.label);
  const poor = score != null && score < 30;
  const locations = job.location?.split(';').map(s => s.trim()) ?? [];
  const multiple = locations.length > 2 || (locations.length === 2 && locations[1] !== 'United States');
  const arrangement = mode && !locations[0]?.toLowerCase().includes(mode.toLowerCase()) && <> · <b>{mode}</b></>;
  const salary = job.salary || job.snapshot?.pay || 'Pay unlisted';
  const pay = salary.replace(/^USD (\d+)[–-](\d+)(?: year)?$/, (_, low, high) =>
    '$' + Number(low) / 1000 + 'k–$' + Number(high) / 1000 + 'k');
  return <header className="dossier-heading">
    <div className="g-label">{[job.company, job.company_type, job.company_size, job.weekly_focus && `This week #${job.weekly_focus}`].filter(Boolean).join(' · ')}</div>
    <h1>{job.title}</h1>
    <div className="dossier-meta">
      {multiple ? <Detail detail={<><strong>All locations</strong>{locations.join(' · ')}</>}>
        {locations[0]} +{locations.length - 1}{arrangement}
      </Detail> : <span>{locations[0] || 'Location unlisted'}{arrangement}</span>}
      {estimate ? <Detail detail={<><strong>Annual pay estimate</strong>
        Median low and high for this title and city from the past 90 days. Sources in your search include {estimate.employers.join(', ')}.
      </>}><b>Estimate {estimate.range}/yr</b></Detail> : <span><b>{pay}</b></span>}
      {age && <span>{age}</span>}
      {job.previous_listing && <span>Similar listing {job.previous_listing}</span>}
      {job.posting_level && (job.posting_level.level !== 'Unknown' || job.posting_level.evidence) && <span>{levelLabel(job.posting_level)}</span>}
      {job.company_history_tags?.map(tag => <span className="company-warning" key={tag}>{tag}</span>)}
      {job.saved_in_other_searches?.map(name => <span key={name}>Saved in {name}</span>)}
    </div>
    {score != null && <div className="dossier-fit">
      <span>{Math.round(score)}<sup>%</sup></span>
      <div className="g-label">{score >= 75 ? 'Strong fit' : score >= 60 ? 'Good fit' : score >= 45 ? 'Moderate fit' : score >= 30 ? 'Weak fit' : 'Poor fit'}
        <div aria-hidden="true">{Array.from({length:10}, (_, i) => <i key={i} className={i < Math.round(score / 10) ? 'on' : ''}/>)}</div>
      </div>
    </div>}
    {poor && <p className="dossier-ranking">{gaps?.length ? 'No profile evidence for ' + gaps.join(' or ')
      : 'Limited overlap with your profile. Review the requirements before applying.'}</p>}
    {job.rank_reason && <p className="dossier-ranking">Rank · {job.rank_reason}</p>}
  </header>;
}

function Skills({label, skills = []}: {label:string; skills?: Skill[]}) {
  const [expanded, setExpanded] = useState(false);
  const limit = label === 'Required' ? 4 : 3;
  if (!skills.length) return null;
  return <section className="dossier-row" aria-label={label}>
    <h2 className="g-label">{label}</h2>
    <div className="dossier-chips">
      {(expanded ? skills : skills.slice(0, limit)).map(({label, status, evidence, reason}) => <Detail className={status} key={label}
        detail={<><strong>Job posting</strong>{evidence}
          <strong>Profile · {{matched:'Matched', gap:'Gap', neutral:'Unverified'}[status]}</strong>{reason}</>}>
        <b aria-label={status}>{status === 'matched' ? <Check size={13}/> : status === 'gap' ? '!' : '–'}</b>{label}
      </Detail>)}
      {skills.length > limit && <button type="button" aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}>{expanded ? 'Show less' : `+${skills.length - limit} more`}</button>}
    </div>
    <span className="dossier-count"><b>{skills.filter(s => s.status === 'matched').length}</b>/{skills.length}</span>
  </section>;
}

export function Dossier({job}: {job: Card['job']}) {
  const snapshot = job.snapshot;
  const company = job.company_summary?.endsWith('is the listed employer. See the full posting for company details.') ? '' : job.company_summary;
  const brief = [job.role_summary, job.brief, snapshot?.role_overview, snapshot?.duties[0]]
    .find(text => text?.trim() && !text.startsWith('See the full posting for the duties of this '));
  const fallback = /listed on behalf of/i.test(brief ?? '') && job.description?.split(/\n\s*\n/).find(line =>
    !/listed on behalf of/i.test(line) && line.trim());
  return <>
    {(company || brief) && <section className="dossier-row dossier-summary">
      {company && <>
        <h2 className="g-label">Company</h2>
        <p className="dossier-company" title={company}>{company}</p>
      </>}
      {brief && <><h2 className="g-label">Role</h2>
      <p title={fallback || brief}>{fallback || brief}</p></>}
    </section>}
    <Skills label="Required" skills={job.required_skills}/>
    <Skills label="Preferred" skills={job.preferred_skills}/>
  </>;
}

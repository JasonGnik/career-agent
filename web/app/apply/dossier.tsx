import { useId, useRef, type ReactNode } from 'react';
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
  const days = Math.floor((Date.now() - Date.parse(date)) / 86400000);
  return days > 0 ? 'Posted ' + days + 'd ago' : 'Posted today';
}

export function DossierHeader({job}: {job: Card['job']}) {
  const score = job.overall;
  const mode = job.snapshot?.work_arrangement || (job.remote_status !== 'unknown' && job.remote_status);
  const age = posted(job.posted_at);
  const locations = job.location?.split(';').map(s => s.trim()) ?? [];
  const multiple = locations.length > 2 || (locations.length === 2 && locations[1] !== 'United States');
  const arrangement = mode && mode.toLowerCase() !== job.location?.toLowerCase() && <> · <b>{mode}</b></>;
  const salary = job.salary || job.snapshot?.pay || 'Pay unlisted';
  const pay = salary.replace(/^USD (\d+)[–-](\d+)(?: year)?$/, (_, low, high) =>
    '$' + Number(low) / 1000 + 'k–$' + Number(high) / 1000 + 'k');
  return <header className="dossier-heading">
    <div className="g-label">{[job.company, job.company_type, job.company_size].filter(Boolean).join(' · ')}</div>
    <h1>{job.title}</h1>
    <div className="dossier-meta">
      {multiple ? <Detail detail={<><strong>All locations</strong>{locations.join(' · ')}</>}>
        {locations[0]} +{locations.length - 1}{arrangement}
      </Detail> : <span>{locations[0] || 'Location unlisted'}{arrangement}</span>}
      <span><b>{pay}</b></span>
      {age && <span>{age}</span>}
      <span>{levelLabel(job.posting_level)}</span>
    </div>
    {score == null ? <div className="dossier-fit g-label">Unscored</div> : <div className="dossier-fit">
      <div className="g-label">Match score</div>
      <span>{score}<sup>{job.decision ? '/100' : '%'}</sup></span>
    </div>}
  </header>;
}

function Skills({label, skills = []}: {label:string; skills?: Skill[]}) {
  return <section className="dossier-row" aria-label={label}>
    <h2 className="g-label">{label}</h2>
    <div className="dossier-chips">
      {skills.length === 0 && <span className="graphite-detail">Not specified</span>}
      {skills.map(({label, status, evidence, reason}) => <Detail className={status} key={label}
        detail={<><strong>Job posting</strong>{evidence}
          <strong>Profile · {{matched:'Matched', gap:'Gap', neutral:'Unverified'}[status]}</strong>{reason}</>}>
        <b aria-label={status}>{status === 'matched' ? <Check size={13}/> : status === 'gap' ? '!' : '–'}</b>{label}
      </Detail>)}
    </div>
    {skills.length > 0 && <span className="dossier-count"><b>{skills.filter(s => s.status === 'matched').length}</b>/{skills.length}</span>}
  </section>;
}

export function Dossier({job}: {job: Card['job']}) {
  const criteria = job.matched_criteria ?? [];
  const reason = job.match_reason || (job.decision && {keep: 'Keep', maybe: 'Maybe'}[job.decision]);
  const hasMatch = Boolean(reason || criteria.length);
  return <>
    {hasMatch && <section className="dossier-row dossier-match">
      <h2 className="g-label">Finder match</h2>
      <div>
        {reason && <p>{reason}</p>}
        {criteria.length > 0 && <>
          <h3 className="g-label">Matched criteria</h3>
          <ul role="list" aria-label="Matched criteria">
            {criteria.map((criterion, index) => <li key={index}>{criterion}</li>)}
          </ul>
        </>}
      </div>
    </section>}
    <section className="dossier-row"><h2 className="g-label">Brief</h2>
      <p>{job.brief || job.snapshot?.role_overview || job.snapshot?.duties[0] || 'See the employer posting for role details.'}</p>
    </section>
    {!hasMatch && <>
      <Skills label="Required" skills={job.required_skills}/>
      <Skills label="Preferred" skills={job.preferred_skills}/>
    </>}
  </>;
}

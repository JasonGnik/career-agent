import { Check } from 'lucide-react';
import type { Skill } from '../types';
import type { Card } from './state';

function posted(date?: string) {
  if (!date || !Number.isFinite(Date.parse(date))) return;
  const days = Math.floor((Date.now() - Date.parse(date)) / 86400000);
  return days > 0 ? 'Posted ' + days + 'd ago' : 'Posted today';
}

export function DossierHeader({job}: {job: Card['job']}) {
  const score = job.rank_score ?? job.overall;
  const mode = job.snapshot?.work_arrangement || (job.remote_status !== 'unknown' && job.remote_status);
  const age = posted(job.posted_at);
  const locations = job.location?.split(';').map(s => s.trim()) ?? [];
  const location = locations.length === 2 && locations[1] === 'United States' ? locations[0] : locations.length > 2 ? locations[0] + ' +' + (locations.length - 1) : job.location;
  const salary = job.salary || job.snapshot?.pay || 'Pay unlisted';
  const pay = salary.replace(/^USD (\d+)[–-](\d+)(?: year)?$/, (_, low, high) =>
    '$' + Number(low) / 1000 + 'k–$' + Number(high) / 1000 + 'k');
  return <header className="dossier-heading">
    <div className="g-label">{[job.company, job.company_type, job.company_size].filter(Boolean).join(' · ')}</div>
    <h1>{job.title}</h1>
    <div className="dossier-meta">
      <span title={job.location}>{location || 'Location unlisted'}{mode && mode.toLowerCase() !== job.location?.toLowerCase() && <> · <b>{mode}</b></>}</span>
      <span><b>{pay}</b></span>
      {age && <span>{age}</span>}
    </div>
    {score != null && <div className="dossier-fit" title={job.rank_reason ?? undefined}>
      <span>{Math.round(score)}<sup>%</sup></span>
      <div className="g-label">{score >= 75 ? 'Strong fit' : score >= 60 ? 'Good fit' : score >= 45 ? 'Moderate fit' : score >= 30 ? 'Weak fit' : 'Poor fit'}
        <div aria-hidden="true">{Array.from({length:10}, (_, i) => <i key={i} className={i < Math.round(score / 10) ? 'on' : ''}/>)}</div>
      </div>
    </div>}
  </header>;
}

function Skills({label, skills = []}: {label:string; skills?: Skill[]}) {
  return <section className="dossier-row" aria-label={label}>
    <h2 className="g-label">{label}</h2>
    <div className="dossier-chips">
      {skills.length === 0 && <span className="graphite-detail">Not specified</span>}
      {skills.map(({label, status}) => <span className={status} key={label}>
        <b aria-label={status}>{status === 'matched' ? <Check size={13}/> : status === 'gap' ? '!' : '–'}</b>{label}
      </span>)}
    </div>
    {skills.length > 0 && <span className="dossier-count"><b>{skills.filter(s => s.status === 'matched').length}</b>/{skills.length}</span>}
  </section>;
}

export function Dossier({job}: {job: Card['job']}) {
  return <>
    <section className="dossier-row"><h2 className="g-label">Brief</h2>
      <p>{job.brief || job.snapshot?.role_overview || job.snapshot?.duties[0] || 'See the employer posting for role details.'}</p>
    </section>
    <Skills label="Required" skills={job.required_skills}/>
    <Skills label="Preferred" skills={job.preferred_skills}/>
  </>;
}

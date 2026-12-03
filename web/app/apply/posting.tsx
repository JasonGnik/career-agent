import { Snapshot } from '../finder/job-card';
import { boardName, postingLink, type Card } from './state';

export function Posting({card}: {card: Card}) {
  const job = card.job;
  const url = postingLink(job);
  const location = [job.location, job.remote_status !== 'unknown' && job.remote_status].filter(Boolean).join(' · ');
  return <section className="graphite-posting" aria-label="Job posting">
    <header className="graphite-spec-head g-label"><h2>Job details</h2><span>#{card.finder_id}</span></header>
    <dl className="graphite-spec">
      <div><dt>Company</dt><dd>{job.company}</dd></div>
      <div><dt>Role</dt><dd><h1>{job.title}</h1></dd></div>
      <div><dt>Location</dt><dd>{location || 'Unlisted'}</dd></div>
      <div><dt>Type</dt><dd>{job.employment_type || 'Unlisted'}</dd></div>
    </dl>
    <h2 className="g-label">Role overview</h2>
    <p className="graphite-description">{job.description || 'No description was saved for this posting.'}</p>
    {job.snapshot && <Snapshot snapshot={job.snapshot}/>}
    <div className="graphite-posting-meta">
      {url && <a href={url.href} target="_blank" rel="noreferrer">Employer posting ↗</a>}
      <p>{[boardName(job), !job.snapshot && job.salary, job.posted_at && 'Posted ' + job.posted_at.slice(0, 10)].filter(Boolean).join(' · ')}</p>
      {job.overall != null && <p>Finder {job.overall} · {job.band}</p>}
      <p>Prep cost ${(card.cost_usd ?? 0).toFixed(4)}{card.held_usd ? ' · Outstanding reservation $' + card.held_usd.toFixed(4) : ''}</p>
    </div>
  </section>;
}

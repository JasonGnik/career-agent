import { postingLink, type Card } from './state';

export function Posting({card}: {card: Card}) {
  const {job} = card;
  const snapshot = job.snapshot;
  const url = postingLink(job);
  const mode = snapshot?.work_arrangement || (job.remote_status !== 'unknown' && job.remote_status);
  const requirements = snapshot?.required.length ? snapshot.required :
    [snapshot?.experience].filter((item): item is string => !!item && item !== 'Experience not listed');
  return <section className="graphite-posting" aria-label="Job posting">
    <header className="graphite-spec-head g-label"><h2>Job details</h2>
      {url && <a href={url.href} target="_blank" rel="noreferrer">Employer posting ↗</a>}
    </header>
    <dl className="graphite-spec">
      <div><dt>Company</dt><dd>{job.company}</dd></div>
      <div><dt>Role</dt><dd><h1>{job.title}</h1></dd></div>
      <div><dt>Location</dt><dd>{job.location || 'Unlisted'}{mode && <span className="graphite-location-mode">{mode}</span>}</dd></div>
      <div><dt>Pay</dt><dd>{snapshot?.pay || job.salary || 'Unlisted'}</dd></div>
    </dl>
    <div className="graphite-brief">
      {snapshot?.company_about && <section>
        <h2 className="g-label">What the company does</h2>
        <p>{snapshot.company_about}</p>
      </section>}
      {(snapshot?.role_overview || !!snapshot?.duties.length) && <section>
        <h2 className="g-label">What the job expects</h2>
        {snapshot.role_overview && <p>{snapshot.role_overview}</p>}
        {!!snapshot.duties.length && <ul>{snapshot.duties.slice(0, 3).map(duty => <li key={duty}>{duty}</li>)}</ul>}
      </section>}
      {!!requirements.length && <section>
        <h2 className="g-label">Requirements</h2>
        <ul>{requirements.map(requirement => <li key={requirement}>{requirement}</li>)}</ul>
      </section>}
    </div>
  </section>;
}

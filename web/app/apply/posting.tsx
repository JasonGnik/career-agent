import { postingLink, type Card } from './state';
import { postingBrief, type PostingBlock } from './posting-sections';

export function Posting({card}: {card: Card}) {
  const {job} = card;
  const snapshot = job.snapshot;
  const url = postingLink(job);
  const mode = snapshot?.work_arrangement || (job.remote_status !== 'unknown' && job.remote_status);
  return <section className="graphite-posting" aria-label="Job posting">
    <header className="graphite-spec-head g-label"><h2>Job details</h2>
      {url && <a href={url.href} target="_blank" rel="noreferrer">Employer posting ↗</a>}
    </header>
    <dl className="graphite-spec">
      <div><dt>Company</dt><dd>{job.company}</dd></div>
      <div><dt>Role</dt><dd>{job.title}</dd></div>
      <div><dt>Location</dt><dd>{job.location || 'Unlisted'}{mode && <span className="graphite-location-mode">{mode}</span>}</dd></div>
      <div><dt>Pay</dt><dd>{snapshot?.pay || job.salary || 'Unlisted'}</dd></div>
      {job.rank_score != null && <div><dt>Rank score</dt><dd>{job.rank_score} points
        {job.overall != null && <span className="graphite-detail"> · Overall {job.overall}/100</span>}
        {job.rank_reason && <p className="graphite-detail">{job.rank_reason}</p>}
      </dd></div>}
      {job.rank_score == null && job.rank_reason && <div><dt>Ranking</dt><dd>{job.rank_reason}</dd></div>}
    </dl>
    <div className="graphite-brief">
      {postingBrief(job).map(section => <section key={section.heading}>
        <h2 className="g-label">{section.heading}</h2>
        {'groups' in section ? section.groups.map(group => <div key={group.heading} className="graphite-qualification">
          <h3>{group.heading}</h3>
          <PostingBlocks blocks={group.blocks} />
        </div>) : <PostingBlocks blocks={section.blocks} />}
      </section>)}
    </div>
    {job.description && <details><summary>Original listing</summary><p style={{whiteSpace:"pre-line"}}>{job.description}</p></details>}
  </section>;
}

function PostingBlocks({blocks}: {blocks: PostingBlock[]}) {
  return blocks.map((block, blockIndex) => block.kind === 'paragraph'
    ? <p key={blockIndex}>{block.text}</p>
    : <ul key={blockIndex}>{block.items.map((item, itemIndex) => <li key={itemIndex}>{item}</li>)}</ul>);
}

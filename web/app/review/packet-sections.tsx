import { ArrowUpRight, Check, ChevronRight } from 'lucide-react';
import { useId, useState } from 'react';
import type { ApplicationReview, Job, PacketAnswer, ResumeChange, ReviewPacket, TailoringClaim } from '../types';
import { LineEditor } from './line-editor';
import type { Section } from './status';
import { criterionSummary, payLabel } from './summary';

function externalUrl(value?: string | null) {
  if (!value) return null;
  try {
    const url = new URL(value);
    return ['http:', 'https:'].includes(url.protocol) ? url.href : null;
  } catch {
    return null;
  }
}

function Citation({ fact }: { fact: Pick<ReviewPacket['evidence'][string], 'source_kind' | 'source_ref' | 'confidence'> }) {
  if (fact.source_kind === 'posting') {
    const url = externalUrl(fact.source_ref);
    return <cite>{url ? <a href={url}>Employer posting</a> : 'Employer posting'}</cite>;
  }
  const document = fact.source_kind === 'resume' || fact.source_kind === 'linkedin';
  return <cite>{document
    ? <a href={`/api/documents/${encodeURIComponent(fact.source_ref)}/original`}>Original {fact.source_kind === 'linkedin' ? 'LinkedIn PDF' : 'resume'}</a>
    : fact.source_kind + ' · ' + fact.source_ref} · {Math.round(fact.confidence * 100)}% confidence</cite>;
}

function citedIds(ids: string[], packet: ReviewPacket) {
  return [...new Set(ids)].filter(id => packet.evidence[id]);
}

function SourceQuotes({ ids, packet, shownText }: { ids: string[]; packet: Pick<ReviewPacket, 'evidence'>; shownText?: string | null }) {
  return ids.map(id => {
    const fact = packet.evidence[id];
    return fact.quote === shownText ? <Citation key={id} fact={fact} /> :
      <blockquote key={id}>{fact.quote}<Citation fact={fact} /></blockquote>;
  });
}

export function StretchEvidence({ job, packet }: {
  job: Pick<Job, 'stretch_evidence' | 'stretch_gaps'>; packet: Pick<ReviewPacket, 'evidence'>;
}) {
  return <details className="rv-evidence"><summary>Overlap and gaps</summary>
    <h3 className="rv-kicker">Profile evidence</h3>
    <ul>{job.stretch_evidence?.map(id => <li key={id}><code>{id}</code>
      {packet.evidence[id] && <SourceQuotes ids={[id]} packet={packet} />}</li>)}</ul>
    <h3 className="rv-kicker">Gaps identified by the model</h3>
    <ul>{job.stretch_gaps?.map((gap, i) => <li key={i}>{gap}</li>)}</ul>
  </details>;
}

function ClaimList({ claims }: { claims: TailoringClaim[] }) {
  return <ul>{claims.map((claim, i) => <li key={i}>
    {claim.text} · {claim.basis && claim.basis + ' · '}{claim.verdict || claim.kind}
    {claim.reason && <p>{claim.reason}</p>}
    <small>{claim.fact_ids.join(', ')}</small>
  </li>)}</ul>;
}

function Attempts({ line }: { line: ResumeChange }) {
  return line.attempts?.filter(a => a.verdict !== 'supported').map((a, i) =>
    <details className="rv-evidence" key={i}>
      <summary>Attempt {a.attempt} · {a.verdict}</summary>
      <p>{a.after}</p><p>{a.reason}</p><small>{a.fact_ids.join(', ')}</small><ClaimList claims={a.claims} />
    </details>);
}

function Requirements({ packet }: { packet: ReviewPacket }) {
  const map = packet.resume.requirement_map;
  if (!map) return null;
  if (map.status === 'disabled') return <p>Requirement assessment was disabled for this packet.</p>;
  return <details className="rv-evidence">
    <summary>Base resume requirement map · {Object.entries(map.counts).map(([state, n]) => n + ' ' + state).join(' · ')}</summary>
    {map.status === 'incomplete' && <p>Requirement assessment incomplete.</p>}
    {map.requirements.map(r => <div key={r.quote}>
      <blockquote>{r.quote}<cite>Original posting</cite></blockquote>
      <p>Model assessment · {r.priority} · {r.state}</p><p>{r.reason}</p>
      {r.base_indices.length > 0 && <small>Base lines {r.base_indices.map(i => i + 1).join(', ')}</small>}
      {r.fact_ids.length > 0 && <small>Fact IDs · {r.fact_ids.join(', ')}</small>}
      <SourceQuotes ids={citedIds(r.fact_ids, packet)} packet={packet} />
    </div>)}
  </details>;
}

function ChangedLine({ line, packet }: { line: ResumeChange; packet: ReviewPacket }) {
  const [showEvidence, setShowEvidence] = useState(false);
  const evidenceId = useId();
  const ids = citedIds(line.fact_ids, packet);
  const toggle = ids.length > 0 && <button type="button" className="rv-line-evidence"
    aria-expanded={showEvidence} aria-controls={evidenceId} onClick={() => setShowEvidence(!showEvidence)}>Evidence</button>;
  const moved = line.old_index !== null && line.new_index !== null && line.old_index !== line.new_index;
  return <div className="rv-change">
    {line.before !== null && <div className="rv-line rv-base">
      <span className="rv-kicker">Base{moved && <small>Line {line.old_index! + 1}</small>}</span><del>{line.before}</del>
      {line.after === null && toggle}
    </div>}
    {line.after !== null && <div className="rv-line rv-tailored">
      <span className="rv-kicker">{line.status === 'added' ? 'Added' : 'Tailored'}{moved && <small>Line {line.new_index! + 1}</small>}</span>
      <ins>{line.after}</ins>{toggle}
    </div>}
    {line.new_index !== null && <LineEditor document="resume" index={line.new_index} />}
    {line.status === 'dropped' && <div className="rv-annotation">Removed from tailored resume</div>}
    {line.flags.map(reason => <p key={reason} className="rv-annotation">{reason}</p>)}
    {line.verdict && <p className="rv-annotation">Line verdict · {line.verdict}</p>}
    <Attempts line={line} />
    {ids.length > 0 && <div id={evidenceId} className="rv-line-quotes" hidden={!showEvidence}><ClaimList claims={line.claims} /><SourceQuotes ids={ids} packet={packet} /></div>}
  </div>;
}

function Resume({ packet }: { packet: ReviewPacket }) {
  const diff = packet.resume.diff;
  const changed = diff.filter(line => line.status !== 'unchanged');
  const groups: ResumeChange[][] = [];
  for (const line of diff) {
    const previous = groups[groups.length - 1];
    if (previous && line.status === 'unchanged' && previous[0].status === 'unchanged') previous.push(line);
    else groups.push([line]);
  }
  const reworded = changed.length > 0 && changed.every(line => line.status === 'reworded');
  return <div className="rv-panel-stack">
    <h2 className="rv-kicker">{changed.length} {changed.length === 1 ? 'line' : 'lines'} {reworded ? 'rewritten' : 'changed'} for this role</h2>
    <Requirements packet={packet} />
    {groups.map((group, i) => group[0].status === 'unchanged' ? <details className="rv-unchanged" key={i}>
      <summary><ChevronRight size={14} aria-hidden />{group.length} unchanged {group.length === 1 ? 'line' : 'lines'}
        {changed.length > 0 && (i === 0 ? ' above' : i === groups.length - 1 ? ' below' : '')}</summary>
      <ul>{group.map(line => <li key={line.old_index}>{line.before}
        {line.flags.map(flag => <small key={flag}>{flag}</small>)}
        {line.new_index !== null && <LineEditor document="resume" index={line.new_index} />}
        <Attempts line={line} />
        <SourceQuotes ids={citedIds(line.fact_ids, packet)} packet={packet} shownText={line.before} />
      </li>)}</ul>
    </details> : <ChangedLine key={i} line={group[0]} packet={packet} />)}
  </div>;
}

function CoverLetter({ packet }: { packet: ReviewPacket }) {
  const letter = packet.cover_letter;
  const paragraphs = new Map<number, number[]>();
  letter.sentences.forEach((sentence, index) => {
    const group = paragraphs.get(sentence.paragraph_index);
    if (group) group.push(index);
    else paragraphs.set(sentence.paragraph_index, [index]);
  });
  const withheld = letter.attempts?.filter(a => a.verdict !== 'supported' || a.omitted_reason) ?? [];
  return <div className="rv-panel-stack">
    <h2 className="rv-kicker">Tailored cover letter</h2>
    {!!letter.instructions?.quotes?.length && <details><summary>Employer letter instructions</summary>
      {letter.instructions.quotes.map((q, i) => <blockquote key={i}>{q}</blockquote>)}</details>}
    {!letter.text && <p>{letter.instructions?.state === 'prohibited' ? 'The employer asks applicants to omit the letter.' :
      letter.instructions?.state === 'disabled' ? 'Model writing was disabled for this packet.' : 'No letter is attached.'}</p>}
    <div className="rv-letter">{paragraphs.size ? [...paragraphs].sort(([a], [b]) => a - b).map(([paragraph, indices]) =>
      <div className="rv-letter-paragraph" key={paragraph}>{indices.map(i =>
        <div key={i}>{letter.sentences[i].text}<LineEditor document="cover" index={i} /></div>)}</div>
    ) : (letter.paragraphs.length ? letter.paragraphs : letter.text ? [letter.text] : []).map((text, i) => <p key={i}>{text}</p>)}</div>
    {letter.flags.length > 0 && <ul className="rv-notes">{letter.flags.map(flag => <li key={flag}>{flag}</li>)}</ul>}
    {letter.sentences.length > 0 && <details className="rv-evidence"><summary>Sentence checks ({letter.sentences.length})</summary>
      {letter.sentences.map((s, i) => <details key={i}><summary>Sentence {i + 1} · {s.verdict ?? (s.grounded ? 'grounded' : 'needs review')}</summary>
        <p>{s.text}</p><ClaimList claims={s.claims} />
        <SourceQuotes ids={citedIds(s.fact_ids, packet)} packet={packet} />
      </details>)}</details>}
    {withheld.length > 0 && <details className="rv-evidence"><summary>Withheld wording ({withheld.length})</summary>
      {withheld.map((a, i) => <div key={i}><strong>Paragraph {a.paragraph_index + 1}, sentence {a.sentence_index + 1} · attempt {a.attempt}</strong>
        <p>{a.text}</p><p>{a.verdict} · {a.omitted_reason ?? a.reason}</p><ClaimList claims={a.claims} />
        <SourceQuotes ids={citedIds(a.fact_ids, packet)} packet={packet} /></div>)}</details>}
  </div>;
}

function Answer({ answer, flagged }: { answer: PacketAnswer; flagged: boolean }) {
  const value = Array.isArray(answer.value) ? answer.value.join(', ') : answer.value;
  return <li className={'rv-answer' + (flagged ? ' rv-answer-flagged' : '')}>
    <div className="rv-panel-head"><strong>{answer.label}</strong><small>{answer.required ? 'Required' : 'Optional'}</small></div>
    <p>{value || 'Left blank'}</p>
    {flagged && <small><b>May need review</b>{value && ' · ' + Math.round(answer.confidence * 100) + '% confidence'}{answer.reason && ' · ' + answer.reason}</small>}
    {(answer.source || answer.evidence.length > 0) && <details className="rv-evidence"><summary>Answer source</summary>
      {answer.source && <p>{answer.source.replaceAll('_', ' ')}</p>}
      {answer.evidence.map((fact, i) => <blockquote key={i}>{fact.quote}<Citation fact={fact} /></blockquote>)}
    </details>}
  </li>;
}

function PreparedForm({ review }: { review: ApplicationReview }) {
  const url = externalUrl(review.page_url);
  return <details className="rv-verified">
    <summary>Prepared employer form</summary>
    <p>Observed on the employer form before approval</p>
    <dl>{review.fields.map((field, i) => <div key={i}><dt>{field.label || field.type}</dt>
      <dd>{typeof field.checked === 'boolean' && ['checkbox', 'radio'].includes(field.type)
        ? (field.checked ? 'Checked' : 'Unchecked') : field.option_label || field.value || 'Left blank'}</dd>
      {field.review_reason && <dd>{field.review_reason}</dd>}
    </div>)}</dl>
    {!!review.attachments.length && <p>Attachments · {review.attachments.join(', ')}</p>}
    {review.model_assessments.map((assessment, i) => <details className="rv-evidence" key={i}>
      <summary>Model assessment · {assessment.question}</summary>
      <p>{assessment.answer}</p><p>{assessment.explanation}</p>
      {assessment.evidence.map((evidence, j) => <blockquote key={j}>{evidence.quote}<cite>{evidence.source_id}</cite></blockquote>)}
    </details>)}
    {url && <a href={url} target="_blank" rel="noopener noreferrer">Open the employer form <ArrowUpRight size={14} aria-hidden /></a>}
  </details>;
}

function Answers({ packet, review, flagged }: { packet: ReviewPacket; review: ApplicationReview | null; flagged: Set<string> }) {
  const sections = Object.entries(packet.answers).sort(([a], [b]) => Number(flagged.has(b)) - Number(flagged.has(a)));
  const coverage = packet.answer_coverage;
  return <div className="rv-panel-stack">
    <div className="rv-panel-head"><h2 className="rv-kicker">Proposed form answers</h2>
      {coverage && <strong>{coverage.answered_required} of {coverage.required_fields} required</strong>}
    </div>
    {sections.length > 0 ? <ul className="rv-answers">{sections.map(([key, answer]) => <Answer key={key} answer={answer} flagged={flagged.has(key)} />)}</ul>
      : <p>{packet.form ? 'No answers in this packet.' : 'The employer form was unavailable when this packet was built.'}</p>}
    {review && <PreparedForm review={review} />}
  </div>;
}

function JobDetails({ packet, job }: { packet: ReviewPacket; job: Job | null }) {
  const url = externalUrl(packet.job.url);
  const criteria = packet.criteria;
  const posted = job?.source_posted_at ? new Date(job.source_posted_at) : null;
  const tags = [job?.employment_type?.replaceAll('_', '-'), payLabel(job), job?.location,
    posted && Number.isFinite(posted.valueOf()) ? 'Posted ' + posted.toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' }) : null].filter(Boolean);
  // A saved posting can be many pages long. Keep its first paragraph on the card.
  const description = (packet.job.description || '').trim();
  const first = description.split(/\n\s*\n/)[0];
  const preview = first.length > 350 ? first.slice(0, 347).replace(/\s+\S*$/, '') + '…' : first;
  return <div className="rv-job">
    <div className="rv-panel-head"><h2 className="rv-kicker">Job details</h2>
      {url && <a href={url} target="_blank" rel="noopener noreferrer">Open the posting <ArrowUpRight size={14} aria-hidden /></a>}
    </div>
    {tags.length > 0 && <ul className="rv-job-tags">{tags.map((tag, i) => <li key={i}>{tag}</li>)}</ul>}
    <p>{preview || 'No posting summary available.'}</p>
    {preview !== description && <details className="rv-evidence"><summary>Full posting text</summary><p>{description}</p></details>}
    <div className="rv-panel-head rv-criteria-heading"><h3 className="rv-kicker">Matches your criteria</h3><strong>{criteria.met} of {criteria.total}</strong></div>
    {criteria.items.length === 0 && <p>No criteria were available for this match.</p>}
    <ul className="rv-criteria">{criteria.items.map((item, i) => {
      const { label, detail } = criterionSummary(item, job);
      const summary = <><b>{label}</b>{detail && <span> · {detail}</span>}</>;
      return <li key={i}><span className={'rv-result rv-' + item.status} aria-label={item.status === 'miss' ? 'Missed' : item.status === 'met' ? 'Met' : 'Unknown'} role="img">
        {item.status === 'met' ? <Check size={12} strokeWidth={3} aria-hidden /> : item.status === 'miss' ? '!' : '?'}
      </span>{item.job_evidence ? <details className="rv-job-source"><summary title="View comparison and posting evidence">{summary}</summary>
        <p>{item.detail}</p>
        <blockquote><q>{item.job_evidence}</q><cite>Original posting</cite></blockquote>
      </details> : <div>{summary}</div>}</li>;
    })}</ul>
  </div>;
}

export function PacketSection({ section, packet, job, review, flagged }: {
  section: Section; packet: ReviewPacket; job: Job | null; review: ApplicationReview | null; flagged: Set<string>;
}) {
  switch (section) {
    case 'resume': return <Resume packet={packet} />;
    case 'cover_letter': return <CoverLetter packet={packet} />;
    case 'answers': return <Answers packet={packet} review={review} flagged={flagged} />;
    case 'job': return <JobDetails packet={packet} job={job} />;
  }
}

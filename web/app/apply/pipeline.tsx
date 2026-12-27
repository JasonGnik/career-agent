import { useEffect, useId, useRef, useState } from 'react';
import type { RecruiterControls } from '../recruiters/contacts';
import { useListPage } from '../list-page';
import { api, accountUrl } from '../api';
import { useAnswerPreparation } from './answer-preparation';
import { companySiteLink } from './company-site';
import { activityReason, boardName, followUpStep, formatManualAnswers, incompleteCheck, pipelineGroups, pipelineStage, postingLink, type PipelineItem } from './state';

type Materials = {letter: string; answers: Record<string, string>};

function CopyText({label, text}: {label: string; text: string}) {
  const textareaId = useId();
  const field = useRef<HTMLTextAreaElement>(null);
  const [message, setMessage] = useState('');
  return <div className="apply-field">
    <div>
      <label htmlFor={textareaId}>{label}</label>
      <textarea id={textareaId} ref={field} readOnly rows={5} value={text}/>
    </div>
    <button className="finder-new" onClick={async () => {
      try {
        await navigator.clipboard.writeText(text);
        setMessage('Copied');
      } catch {
        field.current?.focus();
        field.current?.select();
        setMessage('Text selected. Use your device’s Copy command.');
      }
    }}>Copy {label.toLowerCase()}</button>
    {message && <small role="status">{message}</small>}
  </div>;
}

function ManualMaterials({path, draftId}: {path: string; draftId?: number}) {
  const [materials, setMaterials] = useState<Materials|null>(null);
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState('');
  const [answer, setAnswer] = useState('');
  const preparation = useAnswerPreparation(draftId);
  const preparing = draftId != null && preparation !== 'complete' && preparation !== 'failed';
  useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    api<Materials>(path, {signal})
      .then(updated => { if (!signal.aborted) {setMaterials(updated); setError('');} })
      .catch(cause => {
        if (!signal.aborted) setError(cause instanceof Error ? cause.message : 'Could not load proposed materials.');
      });
    return () => controller.abort();
  }, [path, preparing, attempt]);
  return <div className="apply-fields">
    {preparing && <p role="status">Preparing application answers…</p>}
    {preparation === 'failed' && <p role="alert">Answers couldn’t be prepared.</p>}
    {!preparing && !materials && !error && <p role="status">Loading proposed materials…</p>}
    {error && <><p role="alert">{error}</p>
      <button className="finder-new" onClick={() => {setError(''); setAttempt(n => n + 1);}}>Retry loading materials</button></>}
    {materials && <>
      {Object.keys(materials.answers).length > 0 && <>
        <label>Answers to copy
          <select value={answer} onChange={event => setAnswer(event.target.value)}>
            <option value="">All proposed answers</option>
            {Object.keys(materials.answers).map(label => <option key={label}>{label}</option>)}
          </select>
        </label>
        <CopyText key={answer} label={answer ? 'Selected answer' : 'Proposed answers'}
          text={answer ? materials.answers[answer] : formatManualAnswers(materials.answers)}/>
      </>}
      {materials.letter && <CopyText label="Proposed cover letter" text={materials.letter}/>}
      {!preparing && !materials.letter && !Object.keys(materials.answers).length && <p>No proposed materials are available.</p>}
    </>}
  </div>;
}

function PipelineRow({item, status, manual, retry, review, recruiterControls}: {
  recruiterControls: RecruiterControls;
  item: PipelineItem; status: string; manual: boolean; retry?: (id: number) => Promise<void>;
  review?: (id: number, searchId?: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [readback, setReadback] = useState(item.readback);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!open || !item.has_readback || !item.finder_id) return;
    const controller = new AbortController();
    setFailed(false);
    api<PipelineItem>('/apply-deck/' + item.finder_id + '/detail', {signal: controller.signal})
      .then(card => setReadback(card.readback))
      .catch(() => {if (!controller.signal.aborted) setFailed(true);});
    return () => controller.abort();
  }, [open, item.finder_id, item.has_readback, item.status]);
  const url = postingLink(item.job);
  const companyLink = manual && companySiteLink(item);
  const id = item.finder_id;
  const reason = activityReason(item);
  const role = (item.job.company || 'Company unavailable') + ' · ' + (item.job.title || 'Role unavailable');
  const unconfirmed = item.status === 'submission_unconfirmed';
  const verifying = item.status === 'awaiting_verification' || item.status === 'captcha_pending';
  const canReview = !manual && id != null && ['ready', 'needs_you', 'awaiting_answer'].includes(item.status);
  const materialsPath = id != null ? '/apply-deck/' + id + '/manual-materials'
    : item.id && '/apply-deck/manual-materials?application_id=' + encodeURIComponent(item.id);
  return <tr>
    <th scope="row" aria-label={role}><details onToggle={event => setOpen(event.currentTarget.open)}>
      <summary><strong>{item.job.company || 'Company unavailable'}</strong> · {item.job.title || 'Role unavailable'}</summary>
      {canReview && <p>Review the questions and proposed answers.</p>}
      {reason && !verifying && !incompleteCheck(item) && !item.can_retry_preparation && <p>{reason}</p>}
      {!!item.missing_labels?.length && <><h4>Missing required answers</h4>
        <ul>{item.missing_labels.map((group, index) => <li key={index}>{group.join(' or ')}</li>)}</ul></>}
      {url && !companyLink && !unconfirmed && item.status !== 'captcha_pending' && <p><a href={url.href} target="_blank" rel="noreferrer">Open job posting</a></p>}
      {manual && item.id && ['needs_manual', 'ready', 'needs_you'].includes(item.status) && recruiterControls({
        id: item.id, job: {company: item.job.company ?? '', title: item.job.title ?? ''},
      }, false)}
      {manual && !verifying && open && materialsPath && <ManualMaterials key={materialsPath} path={materialsPath} draftId={item.draft_pending ? id : undefined}/>}
      {retry && id != null && item.can_prepare_workday &&
        <button className="finder-new" onClick={() => void retry(id)}>Return Workday job to review</button>}
      {retry && id != null && item.can_retry_preparation && !item.can_prepare_workday
        && <button className="finder-new" onClick={() => void retry(id)}>Retry preparation</button>}
      {failed && <p role="alert">Could not load field verification.</p>}
      {readback?.map(field => <p key={field.id}>{field.label} · {field.status} · {
        Array.isArray(field.value) ? field.value.join(', ') : field.value}</p>)}
    </details></th>
    <td>{boardName(item.job)}</td>
    <td>{status}
      {(manual || unconfirmed) && <small className="manual-step">{followUpStep(item)}</small>}
    </td>
    <td>
      {companyLink}
      {canReview && review && <button className="finder-new" onClick={() => review(id, item.search_id)}>Open review card</button>}
      {item.screenshot && <a href={accountUrl(item.screenshot)} target="_blank" rel="noreferrer">Screenshot</a>}
    </td>
  </tr>;
}

export function ApplicationPipeline({items, retry, review, recruiterControls}: {
  recruiterControls: RecruiterControls;
  items: PipelineItem[]; retry?: (id: number) => Promise<void>; review?: (id: number, searchId?: string) => void;
}) {
  const rows = items.flatMap(item => {
    const stage = pipelineStage(item);
    return stage ? [{item, ...stage}] : [];
  });
  const [filter, setFilter] = useState('');
  const [message, setMessage] = useState('');
  const matching = rows.filter(row => !filter || row.group === filter);
  const {page, pager, reset} = useListPage(matching);
  const grouped = Object.groupBy(page, row => row.group);
  const label = (group: string) => group === 'Approved, filled as a dry run (not submitted)' ? 'Dry runs' : group;

  async function copy() {
    try {
      await navigator.clipboard.writeText(matching.map(({item, status}) =>
        [item.job.company, item.job.title, status].join(' · ')).join('\n'));
      setMessage(`Copied ${matching.length} ${matching.length === 1 ? 'job' : 'jobs'}.`);
    } catch {
      setMessage('Allow clipboard access to copy this list.');
    }
  }

  return <section id="pipeline" tabIndex={-1} className="apply-overview application-pipeline" aria-label="Application pipeline">
    <div className="activity-tools">
      <select aria-label="Filter by status" value={filter} onChange={e => {setFilter(e.target.value); setMessage(''); reset();}}>
        <option value="">All statuses</option>
        {pipelineGroups.map(group => <option key={group} value={group}>{label(group)}</option>)}
      </select>
      <button disabled={!matching.length} onClick={copy}>Copy list</button>
      {message && <span role="status">{message}</span>}
      {pager}
    </div>
    {!matching.length && <p role="status">{filter ? 'No jobs with this status.' : 'No application activity yet.'}</p>}
    <table aria-label="Review activity">
      <thead><tr>{['Company and role', 'Job board', 'Status', 'Actions'].map(name => <th scope="col" key={name}>{name}</th>)}</tr></thead>
      {pipelineGroups.map(group => {
        const entries = grouped[group];
        if (!entries && (group !== 'Submitted' || filter || rows.some(row => row.group === group))) return null;
        return <tbody key={group}>
          <tr><th colSpan={4} scope="rowgroup"><h2>{label(group)} ({matching.filter(row => row.group === group).length})</h2></th></tr>
          {entries?.map(({item, status}) => <PipelineRow key={item.id ?? item.finder_id} item={item} status={status}
            manual={group === 'Needs attention / manual'} retry={retry} review={review} recruiterControls={recruiterControls}/>)}
        </tbody>;
      })}
    </table>
  </section>;
}

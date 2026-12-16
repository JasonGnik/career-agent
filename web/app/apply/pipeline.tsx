import { useEffect, useId, useRef, useState } from 'react';
import { api, screenshotUrl } from '../api';
import { boardName, followUpStep, formatManualAnswers, pipelineGroups, pipelineStage, postingLink, supportsFill, type PipelineItem } from './state';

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
  const [drafting, setDrafting] = useState(false);
  const [requested, setRequested] = useState(false);
  const [retryAt, setRetryAt] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    async function load() {
      if (draftId != null && requested) {
        setDrafting(true);
        const result = await api<{retry_at?: string}>(`/apply-deck/${draftId}/draft-answers`, {method:'POST', signal});
        if (result.retry_at) setRetryAt(result.retry_at);
      }
      const updated = await api<Materials>(path, {signal});
      if (!signal.aborted) setMaterials(updated);
    }
    load().catch(cause => {
      if (!signal.aborted) setError(cause instanceof Error ? cause.message : 'Could not load proposed materials.');
    }).finally(() => { if (!signal.aborted) setDrafting(false); });
    return () => controller.abort();
  }, [path, draftId, attempt, requested]);
  return <div className="apply-fields">
    {draftId != null && !requested && <button className="finder-new" onClick={() => setRequested(true)}>Yes, draft answers</button>}
    {retryAt && <p role="status">Provider limit reached. Retrying automatically at {new Date(retryAt).toLocaleString()}</p>}
    {drafting && <p role="status">Drafting answers from your profile and résumé…</p>}
    {!drafting && !materials && !error && <p role="status">Loading proposed materials…</p>}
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
      {!materials.letter && !Object.keys(materials.answers).length && <p>No proposed materials are available.</p>}
    </>}
  </div>;
}

function PipelineRow({item, status, manual, retry, review}: {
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
  const id = item.finder_id;
  const unconfirmed = item.status === 'submission_unconfirmed';
  const verifying = item.status === 'awaiting_verification' || item.status === 'captcha_pending';
  const canReview = !manual && id != null && ['ready', 'needs_you', 'awaiting_answer'].includes(item.status);
  const materialsPath = id != null ? '/apply-deck/' + id + '/manual-materials'
    : item.id && '/apply-deck/manual-materials?application_id=' + encodeURIComponent(item.id);
  return <details onToggle={event => setOpen(event.currentTarget.open)}>
    <summary><span>{item.job.company || 'Company unavailable'} · {item.job.title || 'Role unavailable'} · {boardName(item.job)} · {status}</span>
      {(manual || unconfirmed) && <small className="manual-step">{followUpStep(item)}</small>}</summary>
    {canReview && <p>Review the questions and proposed answers.</p>}
    {canReview && review && <button className="finder-new" onClick={() => review(id, item.search_id)}>Open review card</button>}
    {item.reason && !verifying && <p>{item.reason}</p>}
    {!!item.missing_labels?.length && <><h4>Missing required answers</h4>
      <ul>{item.missing_labels.map((group, index) => <li key={index}>{group.join(' or ')}</li>)}</ul></>}
    {url && !unconfirmed && item.status !== 'captcha_pending' && <p><a href={url.href} target="_blank" rel="noreferrer">Open job posting</a></p>}
    {manual && !verifying && open && materialsPath && <ManualMaterials key={materialsPath} path={materialsPath} draftId={item.draft_pending ? id : undefined}/>}
    {retry && id != null && item.can_prepare_workday &&
      <button className="finder-new" onClick={() => void retry(id)}>Return Workday job to review</button>}
    {retry && id != null && item.status === 'needs_manual' && !item.accepted_at
      && (supportsFill(item.job) || (boardName(item.job) === 'Job aggregator' && !item.job.ats))
      && <button className="finder-new" onClick={() => void retry(id)}>Retry preparation</button>}
    {item.screenshot && <p><a href={screenshotUrl(item.screenshot)} target="_blank" rel="noreferrer">Screenshot</a></p>}
    {failed && <p role="alert">Could not load field verification.</p>}
    {readback?.map(field => <p key={field.id}>{field.label} · {field.status} · {
      Array.isArray(field.value) ? field.value.join(', ') : field.value}</p>)}
  </details>;
}

export function ApplicationPipeline({items, retry, review, cost}: {
  items: PipelineItem[]; retry?: (id: number) => Promise<void>; review?: (id: number, searchId?: string) => void; cost?: number;
}) {
  const rows = items.flatMap(item => {
    const stage = pipelineStage(item);
    return stage ? [{item, ...stage}] : [];
  });
  return <section id="pipeline" tabIndex={-1} className="apply-overview application-pipeline" aria-label="Application pipeline">
    <h2>Application pipeline</h2>
    {cost != null && <p>Total preparation spend ${cost.toFixed(4)}</p>}
    {pipelineGroups.map(group => {
      const entries = rows.filter(row => row.group === group);
      if (!entries.length && group !== 'Submitted') return null;
      return <section key={group}>
        <h3>{group === 'Approved, filled as a dry run (not submitted)' ? 'Dry runs' : group} ({entries.length})</h3>
        {entries.map(({item, status}) => <PipelineRow key={item.id ?? item.finder_id} item={item} status={status}
          manual={group === 'Needs attention / manual'} retry={retry} review={review}/>)}
      </section>;
    })}
  </section>;
}

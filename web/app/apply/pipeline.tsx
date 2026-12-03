import { useId, useState } from 'react';
import { api } from '../api';
import { boardName, followUpStep, formatManualAnswers, pipelineGroups, pipelineStage, type PipelineItem } from './state';

type Materials = {letter: string; answers: Record<string, string>};

function CopyText({label, text}: {label: string; text: string}) {
  const textareaId = useId();
  const [message, setMessage] = useState('');
  return <div className="apply-field">
    <div>
      <label htmlFor={textareaId}>{label}</label>
      <textarea id={textareaId} readOnly rows={5} value={text}/>
    </div>
    <button className="finder-new" onClick={async () => {
      try {
        await navigator.clipboard.writeText(text);
        setMessage('Copied');
      } catch {
        setMessage('Select and copy the text above.');
      }
    }}>Copy {label.toLowerCase()}</button>
    {message && <small role="status">{message}</small>}
  </div>;
}

function ManualMaterials({id}: {id: number}) {
  const [materials, setMaterials] = useState<Materials|null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  return <div className="apply-fields">
    {!materials && <button className="finder-new" disabled={busy} onClick={async () => {
      setBusy(true);
      setError('');
      try { setMaterials(await api<Materials>('/apply-deck/' + id + '/manual-materials')); }
      catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not load proposed materials.'); }
      finally { setBusy(false); }
    }}>{busy ? 'Loading…' : 'Show copyable answers and cover letter'}</button>}
    {error && <p role="alert">{error}</p>}
    {materials && <>
      {materials.letter && <CopyText label="Proposed cover letter" text={materials.letter}/>}
      {Object.keys(materials.answers).length > 0 && <CopyText label="Proposed answers" text={formatManualAnswers(materials.answers)}/>}
      {!materials.letter && !Object.keys(materials.answers).length && <p>No proposed materials are available.</p>}
    </>}
  </div>;
}

function PipelineRow({item, status, manual, retry, review}: {
  item: PipelineItem; status: string; manual: boolean; retry?: (id: number) => Promise<void>;
  review?: (id: number) => void;
}) {
  const url = item.job.employer_url || item.job.url;
  const id = item.finder_id;
  const canReview = !manual && id != null && ['ready', 'needs_you'].includes(item.status);
  return <details>
    <summary>{item.job.company || 'Company unavailable'} · {item.job.title || 'Role unavailable'} · {boardName(item.job)} · {status}</summary>
    {(manual || canReview) && <p>{followUpStep(item)}</p>}
    {canReview && review && <button className="finder-new" onClick={() => review(id)}>Open review card</button>}
    {item.reason && <p>{item.reason}</p>}
    {!!item.missing_labels?.length && <><h4>Missing required answers</h4>
      <ul>{item.missing_labels.map((group, index) => <li key={index}>{group.join(' or ')}</li>)}</ul></>}
    {url && /^https?:\/\//i.test(url) && <p><a href={url} target="_blank" rel="noreferrer">
      {item.job.employer_url ? 'Open employer posting' : 'Open job posting'}</a></p>}
    {manual && id != null && <ManualMaterials id={id}/>}
    {retry && id != null && item.status === 'needs_manual' && !item.accepted_at && boardName(item.job) !== 'Workday'
      && <button className="finder-new" onClick={() => void retry(id)}>Retry preparation</button>}
    {item.screenshot && <p><a href={'/api' + item.screenshot} target="_blank" rel="noreferrer">Screenshot</a></p>}
    {item.readback?.map(field => <p key={field.id}>{field.label} · {field.status} · {
      Array.isArray(field.value) ? field.value.join(', ') : field.value}</p>)}
  </details>;
}

export function ApplicationPipeline({items, retry, review, cost}: {
  items: PipelineItem[]; retry?: (id: number) => Promise<void>; review?: (id: number) => void; cost?: number;
}) {
  const rows = items.flatMap(item => {
    const stage = pipelineStage(item);
    return stage ? [{item, ...stage}] : [];
  });
  return <section className="apply-overview application-pipeline" aria-label="Application pipeline">
    <h2>Application pipeline</h2>
    {cost != null && <p>Total preparation spend ${cost.toFixed(4)}</p>}
    {pipelineGroups.map(group => {
      const entries = rows.filter(row => row.group === group);
      if (group === 'Fill in progress' && !entries.length) return null;
      return <section key={group}>
        <h3>{group} ({entries.length})</h3>
        {entries.map(({item, status}) => <PipelineRow key={item.id ?? item.finder_id} item={item} status={status}
          manual={group === 'Needs attention / manual'} retry={retry} review={review}/>)}
      </section>;
    })}
  </section>;
}

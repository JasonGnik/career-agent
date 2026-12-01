'use client';
import { useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { SkipReason } from '../skip-reason';
import { fieldSummary, sourceLabel, type Card, type Field, type Value } from './state';

function AnswerInput({field, value, change, upload, filename}: {
  field: Field; value: Value; change: (v: Value) => void; upload: (file: File) => void; filename?: string
}) {
  const id = 'question-' + field.id;
  if (field.type === 'file') return <><input id={id} type="file" accept="application/pdf" onChange={e => {
    if (e.target.files?.[0]) upload(e.target.files[0]);
  }}/>{filename && <small>{filename}</small>}</>;
  if (field.type === 'unsupported') return <p>Complete this control on the employer form.</p>;
  if (['boolean','single_select','multi_select'].includes(field.type)) {
    const multi = field.type === 'multi_select';
    const options = field.type === 'boolean' ? ['Yes','No'].map(v => ({value:v,label:v})) : field.options;
    return <select id={id} multiple={multi} value={value ?? (multi ? [] : '')} onChange={e =>
      change(multi ? Array.from(e.target.selectedOptions, o => o.value) : e.target.value)}>
      {!multi && <option value="">Choose an answer</option>}{options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}</select>;
  }
  const props = {id, value: typeof value === 'string' ? value : '', onChange:(e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => change(e.target.value)};
  if (field.type === 'textarea') return <textarea rows={3} {...props}/>;
  return <input type={field.type === 'phone' ? 'tel' : ['date','number','email','url'].includes(field.type) ? field.type : 'text'} {...props}/>;
}

export function ApplyCard({card, live, refresh, next}: {card:Card; live:boolean; refresh:()=>Promise<void>; next?:()=>void}) {
  const [edits, setEdits] = useState<Record<string,Value>>({});
  const [names, setNames] = useState<Record<string,string>>({});
  const [letter, setLetter] = useState(card.letter ?? '');
  const [remember, setRemember] = useState(false);
  const [skipping, setSkipping] = useState(false);
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  const [error, setError] = useState('');
  const editRef = useRef<HTMLTextAreaElement>(null);
  const fields = card.form?.fields.filter(f => f.type !== 'hidden') ?? [];
  const letterFields = card.letter_field_ids ?? fields.filter(f => ['file','text','textarea'].includes(f.type)
    && /cover[\s_-]*letter/i.test(f.label + ' ' + f.name)
    && !card.answers?.[f.id]?.reason.includes('personal acknowledgement')).map(f => f.id);
  const showLetter = letterFields.length > 0;
  const values = {...Object.fromEntries(Object.entries(card.answers ?? {}).map(([k,a]) => [k,a.value])), ...edits};
  if (letter !== card.letter) {
    for (const f of fields) {
      if (letterFields.includes(f.id) && !Object.hasOwn(edits,f.id)) {
        values[f.id] = letter.trim() ? (f.type === 'file' ? 'cover_letter' : letter.trim()) : null;
      }
    }
  }
  const summary = fieldSummary(fields, values);
  const needYou = fields.filter(f => summary.missing.includes(f) || (!f.required && !values[f.id] && card.answers?.[f.id]?.needs_review));
  const manual = card.status === 'unsupported';
  async function perform(fn:()=>Promise<void>) {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError('');
    try { await fn(); } catch (e) {setError(e instanceof Error ? e.message : 'Could not save this card.');}
    finally {lock.current = false; setBusy(false);}
  }
  function decide(action: 'accept'|'reject'|'save', anyway=false, note='') {
    return perform(async () => {
      await api('/apply-deck/' + card.finder_id + '/decision', {method:'POST',
        body:JSON.stringify({action, version:card.version, edits, letter, anyway, note, live, remember})});
      await refresh();
    });
  }
  useEffect(() => {
    function key(e:KeyboardEvent) {
      if (busy || skipping || e.repeat || e.altKey || e.ctrlKey || e.metaKey || e.isComposing ||
          (e.target instanceof HTMLElement && e.target.closest('input,textarea,select,[contenteditable=true]'))) return;
      switch (e.key.toLowerCase()) {
        case 'a': if (!manual && !summary.missing.length) { e.preventDefault(); void decide('accept'); } break;
        case 'e': e.preventDefault(); editRef.current?.focus(); break;
        case 'n': e.preventDefault(); setSkipping(true); break;
      }
    }
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown',key);
  });
  const job = card.job;
  return <article className="rv-card apply-card" aria-busy={busy}>
    <header className="rv-intro"><div><p className="rv-kicker">{job.company}</p><h1>{job.title}</h1></div>
      {job.overall != null && <span className="rv-fit">Finder {job.overall} · {job.band}</span>}</header>
    <ul className="rv-job-tags">{[job.location, job.employment_type, job.salary, job.ats].filter(Boolean).map((v,i) => <li key={i}>{v}</li>)}</ul>
    <a href={job.employer_url || job.url} target="_blank" rel="noreferrer">{manual ? 'Apply manually: ' + job.ats : 'Employer posting'} ↗</a>
    {card.already_applied && <p className="rv-flag">Already applied to {job.company} on {card.already_applied}</p>}
    {!manual && <fieldset disabled={busy} className="apply-fields">{showLetter && <><label htmlFor="letter" className="rv-kicker">Cover letter{card.letter_needs_review && ' · Needs review'}</label>
      <textarea id="letter" rows={9} ref={editRef} value={letter} onChange={e => setLetter(e.target.value)}/>
      {card.proof_id && <small>Selected proof point · {card.proof_id}</small>}</>}
      {card.flags?.map(flag => <small key={flag}>{flag}</small>)}
      <h2>Application questions</h2><p>{summary.total} questions · {summary.filled} pre-filled · {needYou.length} need you</p>
      {fields.map(f => {
        const a = card.answers![f.id];
        const changed = Object.hasOwn(edits,f.id);
        const change = (v:Value) => setEdits(prev => ({...prev,[f.id]:v}));
        return <div key={f.id} className={'apply-field' + (summary.missing.includes(f) ? ' missing' : '')}>
          <label htmlFor={'question-' + f.id}>{f.label || f.id}{f.required && ' *'}</label>
          {f.description && <small>{f.description.replace(/<[^>]+>/g,' ')}</small>}
          <AnswerInput field={f} value={values[f.id]} change={change} filename={names[f.id] || card.attachments?.[String(a.value)]}
            upload={file => void perform(async () => {
              const data = new FormData(); data.append('file',file);
              const result = await api<{token:string}>(`/apply-deck/${card.finder_id}/attachment?field=${encodeURIComponent(f.id)}`,{method:'POST',body:data});
              change(result.token); setNames(prev => ({...prev,[f.id]:file.name}));
            })}/>
          <small>{changed ? 'Your edit' : sourceLabel(a)}{!changed && a.value && a.source === 'standard answer' && a.needs_review && ' · Needs review'}{!changed && a.reason && ' · ' + a.reason}</small>
          {!changed && !!a.evidence?.length && <details><summary>Answer evidence</summary>
            {a.evidence.map((item,i) => <p key={i}>{item.quote || (item.finder_id ? 'Approved on Finder job ' + item.finder_id : item.id)}</p>)}</details>}
        </div>;
      })}
      {(Object.keys(edits).length > 0 || fields.some(f => card.answers?.[f.id]?.source === 'model draft')) &&
        <label><input type="checkbox" checked={remember} onChange={e => setRemember(e.target.checked)}/> Save eligible answers for reuse</label>}
      </fieldset>}
    <p className="finder-muted">Prep cost ${(card.cost_usd ?? 0).toFixed(4)}{card.held_usd ? ' · Outstanding reservation $' + card.held_usd.toFixed(4) : ''}</p>
    {error && <p className="rv-message" role="alert">{error}</p>}
    {skipping ? <SkipReason busy={busy} onSave={note => decide('reject',false,note)} onCancel={() => setSkipping(false)}/> :
      <div className="rv-actions">{!manual && <button className="rv-approve" disabled={busy || !!summary.missing.length} onClick={() => decide('accept')}>Accept <kbd>A</kbd></button>}
        {!manual && !!summary.missing.length && <button className="finder-new" disabled={busy} onClick={() => decide('accept',true)}>Accept anyway</button>}
        <button className="rv-skip" disabled={busy} onClick={() => setSkipping(true)}>No <kbd>N</kbd></button>
        {!manual && showLetter && <button className="finder-new" disabled={busy} onClick={() => editRef.current?.focus()}>Edit <kbd>E</kbd></button>}
        {!manual && (letter !== card.letter || Object.keys(edits).length > 0) &&
          <button className="finder-new" disabled={busy} onClick={() => decide('save')}>Save edits</button>}
        {next && <button className="finder-new" disabled={busy} onClick={next}>Next card</button>}
      </div>}
  </article>;
}

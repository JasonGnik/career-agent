'use client';
import { useEffect, useId, useRef, useState } from 'react';
import { api } from '../api';
import { Posting } from './posting';
import { SkipReason } from '../skip-reason';
import { fieldSummary, sourceLabel, type Card, type Field, type Value } from './state';

export function AnswerInput({field, value, change, upload, filename}: {
  field: Field; value: Value; change: (v: Value) => void; upload: (file: File) => void; filename?: string
}) {
  const choicesId = useId();
  const id = 'question-' + field.id;
  if (field.type === 'file') return <><input id={id} aria-label={field.label || field.id} type="file" accept="application/pdf" onChange={e => {
    if (e.target.files?.[0]) upload(e.target.files[0]);
  }}/>{filename && <small>{filename}</small>}</>;
  if (field.raw_type === 'prompt') return <><input id={id} aria-label={field.label} list={choicesId}
    value={typeof value === 'string' ? value : ''} onChange={e => change(e.target.value)}/>
    <datalist id={choicesId}>{field.options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}</datalist></>;
  if (field.type === 'unsupported') return <p>Complete this control on the employer form.</p>;
  if (['boolean','single_select','multi_select'].includes(field.type)) {
    const multi = field.type === 'multi_select';
    const options = field.type === 'boolean' ? ['Yes','No'].map(v => ({value:v,label:v})) : field.options;
    return <select id={id} aria-label={field.label || field.id} multiple={multi} value={value ?? (multi ? [] : '')} onChange={e =>
      change(multi ? Array.from(e.target.selectedOptions, o => o.value) : e.target.value)}>
      {!multi && <option value="">Choose an answer</option>}{options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}</select>;
  }
  const props = {id, 'aria-label': field.label || field.id, value: typeof value === 'string' ? value : '', onChange:(e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => change(e.target.value)};
  if (field.type === 'textarea') return <textarea rows={3} {...props}/>;
  return <input type={field.type === 'phone' ? 'tel' : ['date','number','email','url'].includes(field.type) ? field.type : 'text'} {...props}/>;
}

const number = (value: number) => String(value).padStart(2, '0');

export function ApplyCard({card, live, saveDecision, next}: {
  card: Card; live: boolean; saveDecision: (body: object, animate: boolean) => Promise<void>; next?: () => void
}) {
  const [questionId, setQuestionId] = useState<string>();
  const [isLetter, setIsLetter] = useState(false);
  const article = useRef<HTMLElement>(null);
  const tabs = useRef<HTMLDivElement>(null);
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
  const waiting = card.status === 'awaiting_answer';
  const publicWorkday = card.job.ats === 'workday' && !fields.length;
  const requiresLive = publicWorkday && !live && !card.offline;
  const letterFields = card.letter_field_ids ?? fields.filter(f => ['file','text','textarea'].includes(f.type)
    && /cover[\s_-]*letter/i.test(f.label + ' ' + f.name)
    && !card.answers?.[f.id]?.reason.includes('personal acknowledgement')).map(f => f.id);
  const showLetter = letterFields.length > 0 || !!card.letter;
  const values = {...Object.fromEntries(Object.entries(card.answers ?? {}).map(([k,a]) => [k,a.value])), ...edits};
  if (letter !== (card.letter ?? '')) {
    for (const f of fields) {
      if (letterFields.includes(f.id) && !Object.hasOwn(edits,f.id)) {
        values[f.id] = letter.trim() ? (f.type === 'file' ? 'cover_letter' : letter.trim()) : null;
      }
    }
  }
  const summary = fieldSummary(fields, values);
  const reviewIds = new Set(card.review_question_ids);
  const questions = fields.filter(f => reviewIds.has(f.id));
  async function perform(fn:()=>Promise<void>) {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError('');
    try { await fn(); } catch (e) {setError(e instanceof Error ? e.message : 'Could not save this card.');}
    finally {lock.current = false; setBusy(false);}
  }
  function decide(action: 'accept'|'reject'|'save'|'later', anyway=false, note='') {
    return perform(async () => {
      await saveDecision({action, version:card.version, edits, letter, anyway, note, live, remember}, action === 'accept' || action === 'reject');
    });
  }
  const labels = questions.map(f => f.label || f.id);
  const sections = questions.map(f => f.section?.trim());
  const repeatedSections = new Set(sections.filter((section, i) => sections.indexOf(section) !== i));
  const tabLabels = sections.map((section, i) =>
    section && section.length <= 24 && !repeatedSections.has(section) ? section : labels[i]);
  const question = Math.max(0, questions.findIndex(f => f.id === questionId));
  const field = isLetter ? undefined : questions[question];
  const answer = field ? card.answers?.[field.id] : undefined;
  const changed = isLetter ? letter !== (card.letter ?? '') : field && Object.hasOwn(edits, field.id);
  const dirty = letter !== (card.letter ?? '') || Object.keys(edits).length > 0;

  function move(to: number, focus = false) {
    if (!labels.length || busy) return;
    const position = (to + labels.length) % labels.length;
    setQuestionId(questions[position].id);
    setIsLetter(false);
    const tab = tabs.current?.querySelectorAll<HTMLButtonElement>('button')[position];
    if (tab && tabs.current) {
      const delta = tab.getBoundingClientRect().left - tabs.current.getBoundingClientRect().left;
      if (delta < 0 || delta + tab.offsetWidth > tabs.current.clientWidth) tabs.current.scrollLeft += delta;
      if (focus) tab.focus({preventScroll:true});
    }
  }
  function editLetter() {
    if (!showLetter) return;
    setIsLetter(true);
    requestAnimationFrame(() => editRef.current?.focus());
  }
  useEffect(() => {
    function key(e:KeyboardEvent) {
      const target = e.target;
      const bounds = article.current?.getBoundingClientRect();
      if (!bounds || bounds.bottom <= 0 || bounds.top >= window.innerHeight || busy || skipping ||
          e.repeat || e.altKey || e.shiftKey || e.ctrlKey || e.metaKey || e.isComposing ||
          (target instanceof HTMLElement && (target.closest('input,textarea,select,[contenteditable=true]') ||
           (target !== document.body && !article.current?.contains(target))))) return;
      switch (e.key.toLowerCase()) {
        case 'arrowleft':
        case 'arrowright':
          e.preventDefault();
          move(question + (e.key === 'ArrowLeft' ? -1 : 1), tabs.current?.contains(target as Node));
          break;
        case 'y': if (!requiresLive && !summary.missing.length) {e.preventDefault(); void decide(waiting ? 'save' : 'accept');} break;
        case 'e': if (showLetter) {e.preventDefault(); editLetter();} break;
        case 'n': e.preventDefault(); void decide('reject'); break;
      }
    }
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  });
  function change(value: Value) {
    if (field) setEdits(prev => ({...prev, [field.id]:value}));
  }
  return <article tabIndex={-1} ref={article} className="graphite-card" aria-busy={busy}>
    <i className="graphite-ticks" aria-hidden="true"/>
    <Posting card={card}/>
    <section className="graphite-proposal" aria-label="Proposed application">
      {!!labels.length && <div className="graphite-tabs" ref={tabs} role="tablist" aria-label="Application questions">
        {labels.map((label, i) => <button key={questions[i].id} role="tab" id={'apply-tab-' + i} aria-selected={!isLetter && question === i}
          aria-controls="apply-proposal" tabIndex={question === i ? 0 : -1} disabled={busy} aria-label={label} title={label} onClick={() => move(i)}>
          <span aria-hidden="true">{number(i + 1)}</span><b>{tabLabels[i] || label}</b>
        </button>)}
      </div>}
      <div className="graphite-scroll">
        <div className="graphite-question" key={isLetter ? 'letter' : field?.id} role={isLetter ? undefined : 'tabpanel'} id="apply-proposal"
          aria-labelledby={field ? 'apply-tab-' + question : undefined}>
          {isLetter ? <p className="g-label">Document</p> :
            field && <p className="g-label">Question {number(question + 1)} / {number(labels.length)}</p>}
          <h2>{publicWorkday ? 'Workday questions open after Yes' :
            isLetter ? 'Cover letter' : labels[question] || 'No questions need your answer'}</h2>
          {field?.description && <p className="graphite-detail">{field.description.replace(/<[^>]+>/g,' ')}</p>}
          {requiresLive && <p>Enable live submission to start this Workday application.</p>}
          {publicWorkday ? <p>Yes opens the employer form and fills it with your profile and resume. Any question that needs you returns at the end of this stack.</p> :
          (isLetter || field) && <fieldset className="graphite-answer" disabled={busy}>
            <label className="g-label" htmlFor={isLetter ? 'letter' : field ? 'question-' + field.id : undefined}>
              {isLetter ? 'Proposed cover letter' : 'Proposed answer'}{field?.required && ' · Required'}
            </label>
            {isLetter ? <textarea ref={editRef} id="letter" rows={6} aria-label="Cover letter" value={letter}
              onChange={e => setLetter(e.target.value)}/> : field ? <AnswerInput field={field} value={values[field.id]}
              filename={names[field.id] || card.attachments?.[String(values[field.id])]} change={change}
              upload={file => void perform(async () => {
                const data = new FormData(); data.append('file',file);
                const result = await api<{token:string}>(`/apply-deck/${card.finder_id}/attachment?field=${encodeURIComponent(field.id)}`,{method:'POST',body:data});
                change(result.token); setNames(prev => ({...prev,[field.id]:file.name}));
              })}/> : null}
          </fieldset>}
          {(isLetter || field) && <div className="graphite-source">
            <h3 className="g-label">Source{answer && ' · ' + sourceLabel(answer)}</h3>
            {answer?.evidence?.map((item,i) => <div key={i}>
              {(item.source_kind || item.source_ref) && <small>{[item.source_kind, item.source_ref].filter(Boolean).join(' · ')}</small>}
              {item.quote && <blockquote>{item.quote}</blockquote>}
              {!item.quote && (item.finder_id || item.id) && <p>{item.finder_id ? 'Approved on Finder job ' + item.finder_id : item.id}</p>}
            </div>)}
            {!answer?.evidence?.some(item => item.quote) && <p>No source excerpt recorded.</p>}
            {answer?.reason && <p className="graphite-detail">{answer.reason}</p>}
            {changed && <p>Your edit · Original source shown above</p>}
            {(answer?.needs_review || (isLetter && card.letter_needs_review)) && !changed && <p>Needs review</p>}
          </div>}
          {isLetter && !letterFields.length && <p className="graphite-detail">This form has no cover letter field. Only the application answers will be filled.</p>}
        </div>
        <aside className="graphite-tools" aria-label="Application actions">
          {card.already_applied && <p>Prior application activity at {card.job.company} on {card.already_applied}</p>}
          {card.flags?.map(flag => <p key={flag}>{flag}</p>)}
          {!publicWorkday && <p>{summary.total} questions · {summary.filled} filled · {questions.length} need you</p>}
          {(Object.keys(edits).length > 0 || fields.some(f => card.answers?.[f.id]?.source === 'model draft')) &&
            <label><input type="checkbox" disabled={busy} checked={remember} onChange={e => setRemember(e.target.checked)}/> Save eligible answers for reuse</label>}
          <div className="graphite-extra-actions">
            {showLetter && <button disabled={busy} onClick={editLetter}>Edit cover letter <kbd>E</kbd></button>}
            {isLetter && <button disabled={busy} onClick={() => setIsLetter(false)}>Back to questions</button>}
            {dirty && !waiting && <button disabled={busy} onClick={() => decide('save')}>Save edits</button>}
            {!waiting && !live && !!summary.missing.length && <button disabled={busy} onClick={() => decide('accept', true)}>Yes, with missing answers</button>}
            <button disabled={busy || skipping} onClick={() => setSkipping(true)}>Skip with reason</button>
            {next && !waiting && <button disabled={busy} onClick={next}>Next card</button>}
          </div>
        </aside>
      </div>
    </section>
    <footer className="graphite-decision">
      {error && <p role="alert">{error}</p>}
      {skipping ? <SkipReason busy={busy} onSave={note => decide('reject',false,note)} onCancel={() => setSkipping(false)}/> :
        <div className="graphite-decision-row">
          <div><strong>{waiting ? 'Workday is waiting for your answer' : 'Approve this application?'}</strong><small>← → questions</small></div>
          <p className="graphite-scope">{waiting ? 'Your application tab is open. Answer here to continue.' : <>Yes {live ? 'approves live submission' : 'approves a dry run'}. No skips this application.</>}</p>
          <div className="graphite-buttons">
            <button className="graphite-yes" disabled={busy || requiresLive || !!summary.missing.length} onClick={() => decide(waiting ? 'save' : 'accept')}>
              <kbd aria-hidden="true">Y</kbd> {waiting ? 'Continue application' : 'Yes'}</button>
            {waiting && <button disabled={busy} onClick={() => decide('later')}>Answer later</button>}
            <button disabled={busy} onClick={() => decide('reject')}><kbd aria-hidden="true">N</kbd> No</button>
          </div>
        </div>}
    </footer>
  </article>;
}

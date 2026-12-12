'use client';
import { Fragment, useEffect, useId, useImperativeHandle, useRef, useState, type ReactNode, type Ref } from 'react';
import { api } from '../api';
import { Posting } from './posting';
import { SkipReason } from '../skip-reason';
import { fieldSummary, sourceLabel, type Answer, type Card, type Field, type Value } from './state';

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
  if (field.type === 'multi_select' && field.options.length === 1) {
    const [option] = field.options;
    return <label className="graphite-check"><input id={id} type="checkbox"
      checked={Array.isArray(value) && value.includes(option.value)}
      onChange={e => change(e.target.checked ? [option.value] : [])}/>{option.label}</label>;
  }
  if (['boolean','single_select','multi_select'].includes(field.type)) {
    const multi = field.type === 'multi_select';
    const options = field.type === 'boolean' ? ['Yes','No'].map(v => ({value:v,label:v})) : field.options;
    return <select id={id} aria-label={field.label || field.id} multiple={multi}
      size={multi ? Math.max(2, Math.min(4, options.length)) : undefined} value={value ?? (multi ? [] : '')} onChange={e =>
      change(multi ? Array.from(e.target.selectedOptions, o => o.value) : e.target.value)}>
      {!multi && <option value="">Choose an answer</option>}{options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}</select>;
  }
  const props = {id, 'aria-label': field.label || field.id, value: typeof value === 'string' ? value : '', onChange:(e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => change(e.target.value)};
  if (field.type === 'textarea') return <textarea rows={3} {...props}/>;
  return <input type={field.type === 'phone' ? 'tel' : ['date','number','email','url'].includes(field.type) ? field.type : 'text'} {...props}/>;
}

function AnswerNotes({answer, changed}: {answer?: Answer; changed: boolean}) {
  const reason = answer?.reason === 'No matching candidate fact or saved answer.' ? '' : answer?.reason;
  const reviewReason = ['choice proposal', 'export status proposal', 'export follow-up proposal',
    'personal decision', 'acknowledgement proposal'].includes(answer?.source ?? '');
  if (reviewReason && !changed && !answer?.evidence?.length) return <p className="graphite-detail">{reason}</p>;
  if (!reason && !answer?.evidence?.length && !changed) return null;
  return <details className="graphite-source">
    <summary>{changed ? 'Your edit' : answer?.value ? sourceLabel(answer) : 'Review notes'}</summary>
    {answer?.evidence?.map((item,i) => <div key={i}>
      {item.source_url?.startsWith('https://') ? <a href={item.source_url}>{item.source_ref || 'Source'}</a> :
        (item.source_kind || item.source_ref) && <small>{[item.source_kind, item.source_ref].filter(Boolean).join(' · ')}</small>}
      {item.quote && <blockquote>{item.quote}</blockquote>}
      {!item.quote && (item.finder_id || item.id) && <p>{item.finder_id ? 'Approved on Finder job ' + item.finder_id : item.id}</p>}
    </div>)}
    {reason && <p className="graphite-detail">{reason}</p>}
  </details>;
}

function instructionNode(node: Node, index: number): ReactNode {
  if (node.nodeType === Node.TEXT_NODE) return node.textContent;
  if (!(node instanceof HTMLElement) || node.matches('script,style,template,[hidden]')) return null;
  const children = Array.from(node.childNodes, instructionNode);
  if (node instanceof HTMLAnchorElement) {
    const href = node.getAttribute('href')?.trim();
    if (href && /^https:\/\//i.test(href) && URL.canParse(href)) {
      const url = new URL(href);
      if (!url.username && !url.password) {
        return <a key={index} href={url.href} target="_blank" rel="noopener noreferrer">{children}</a>;
      }
    }
  }
  return <Fragment key={index}>{children}{node.matches('p,div,li,br') && <br/>}</Fragment>;
}

function QuestionInstructions({description}: {description: string}) {
  const [content, setContent] = useState<ReactNode>(null);
  useEffect(() => {
    const template = document.createElement('template');
    template.innerHTML = description;
    setContent(Array.from(template.content.childNodes, instructionNode));
  }, [description]);
  return <details className="graphite-instructions">
    <summary>Question instructions</summary>
    <p className="graphite-detail">{content}</p>
  </details>;
}

export function ApplyCard({card, live, workdayDraft = false, saveDecision, refresh, next, canLeave}: {
  canLeave?: Ref<() => boolean>;
  card: Card; live: boolean; workdayDraft?: boolean; saveDecision: (body: object) => Promise<void>; refresh: () => Promise<void>; next?: () => void
}) {
  const [isLetter, setIsLetter] = useState(false);
  const article = useRef<HTMLElement>(null);
  const [edits, setEdits] = useState<Record<string,Value>>({});
  const [names, setNames] = useState<Record<string,string>>({});
  const [letter, setLetter] = useState(card.letter ?? '');
  const [skipping, setSkipping] = useState(false);
  const [saving, setSaving] = useState(false);
  const [drafting, setDrafting] = useState(!!card.draft_pending);
  const busy = saving || drafting;
  const lock = useRef(false);
  const [error, setError] = useState('');
  const editRef = useRef<HTMLTextAreaElement>(null);
  const draftRequested = useRef(false);
  useEffect(() => {
    if (!card.draft_pending || draftRequested.current) return;
    draftRequested.current = true;
    setDrafting(true);
    void api(`/apply-deck/${card.finder_id}/draft-answers`, {method:'POST'}).then(refresh).catch(() => {
      setError('Could not draft answers. You can enter your own.');
    }).finally(() => setDrafting(false));
  }, [card.draft_pending, card.finder_id, refresh]);
  const fields = card.form?.fields.filter(f => f.type !== 'hidden') ?? [];
  const waiting = card.status === 'awaiting_answer';
  const publicWorkday = card.job.ats === 'workday' && !fields.length;
  const requiresLive = publicWorkday && !live && !workdayDraft && !card.offline;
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
    if (lock.current || drafting) return;
    lock.current = true; setSaving(true); setError('');
    try { await fn(); } catch (e) {setError(e instanceof Error ? e.message : 'Could not save this card.');}
    finally {lock.current = false; setSaving(false);}
  }
  function decide(action: 'accept'|'reject'|'save'|'later', anyway=false, note='') {
    return perform(async () => {
      const approving = action === 'accept' || waiting && action === 'save';
      const reviewed_answers = approving && card.review_question_ids
        ? Object.fromEntries(questions.map(f => [f.id, card.answers?.[f.id]?.value ?? null])) : undefined;
      await saveDecision({action, version:card.version, edits, letter, anyway, note, live, remember:false, reviewed_answers,
        reviewed_snapshot:approving ? card.review_snapshot : undefined});
    });
  }
  const dirty = letter !== (card.letter ?? '') || Object.keys(edits).length > 0;
  useImperativeHandle(canLeave, () => () => !busy && (!dirty || window.confirm('Discard unsaved edits to this card?')));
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
        case 'y': if (!requiresLive && !summary.missing.length) {e.preventDefault(); void decide(waiting ? 'save' : 'accept');} break;
        case 'e': if (showLetter) {e.preventDefault(); editLetter();} break;
        case 'n': e.preventDefault(); void decide('reject'); break;
      }
    }
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  });
  function change(id: string, value: Value) {
    setEdits(prev => ({...prev, [id]:value}));
  }
  return <article tabIndex={-1} ref={article} className="graphite-card" aria-busy={busy}>
    <i className="graphite-ticks" aria-hidden="true"/>
    <Posting card={card}/>
    <section className="graphite-proposal" aria-label="Proposed application">
      <div className="graphite-scroll">
        {drafting && <p role="status">Drafting answers from your profile and résumé…</p>}
        {publicWorkday ? <div className="graphite-question">
          <h2>Workday questions open after Yes</h2>
          {requiresLive && <p>Enable live submission to start this Workday application.</p>}
          <p>Yes opens the employer form and fills it with your profile and resume. Any question that needs you returns at the end of this stack.</p>
        </div> : isLetter ? <div className="graphite-question">
          <h2>Cover letter</h2>
          <fieldset className="graphite-answer" disabled={busy}>
            <textarea ref={editRef} id="letter" rows={6} aria-label="Cover letter" value={letter}
              onChange={e => setLetter(e.target.value)}/>
          </fieldset>
          {!letterFields.length && <p className="graphite-detail">This form has no cover letter field. Only the application answers will be filled.</p>}
        </div> : questions.length ? <div className="graphite-questions">
          {questions.map(field => <div className="graphite-question-item" key={field.id}>
            <h2><label htmlFor={'question-' + field.id}>{field.label || (field.options.length === 1 ? 'Employer acknowledgement' : field.id)}</label>
              {field.required && <small>Required</small>}
            </h2>
            {field.description && <QuestionInstructions description={field.description}/>}
            <fieldset className="graphite-answer" disabled={busy}>
              <AnswerInput field={field} value={values[field.id]}
              filename={names[field.id] || card.attachments?.[String(values[field.id])]} change={value => change(field.id, value)}
              upload={file => void perform(async () => {
                const data = new FormData(); data.append('file',file);
                const result = await api<{token:string}>(`/apply-deck/${card.finder_id}/attachment?field=${encodeURIComponent(field.id)}`,{method:'POST',body:data});
                change(field.id, result.token); setNames(prev => ({...prev,[field.id]:file.name}));
              })}/>
            </fieldset>
            <AnswerNotes answer={card.answers?.[field.id]} changed={Object.hasOwn(edits, field.id)}/>
          </div>)}
        </div> : <div className="graphite-question"><h2>No questions need your answer</h2></div>}
        <aside className="graphite-tools" aria-label="Application actions">
          {card.already_applied && <p>Prior application activity at {card.job.company} on {card.already_applied}</p>}
          {card.flags?.map(flag => <p key={flag}>{flag}</p>)}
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
          <strong>{waiting ? 'Workday is waiting for your answer' : 'Approve this application?'}</strong>
          <p className="graphite-scope">{waiting ? 'Your application tab is open. Answer here to continue.' : <>Yes {live ? 'approves live submission' : workdayDraft ? 'saves a draft on Workday with your résumé' : 'approves a dry run'}. No skips this application.</>}</p>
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

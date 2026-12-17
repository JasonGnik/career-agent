'use client';
import { Button } from '@ui-sdk/react/button';
import { Fragment, useEffect, useId, useImperativeHandle, useRef, useState, type ReactNode, type Ref } from 'react';
import { api } from '../api';
import { CardFacts } from '../interview/missing-fact';
import { Dossier, DossierHeader } from './dossier';
import { Posting } from './posting';
import { SkipReason } from '../skip-reason';
import { RecruiterContacts, type Lookup } from '../recruiters/contacts';
import { reviewSummary, sourceLabel, type Answer, type Card, type Field, type Value } from './state';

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

export function ApplyCard({card, live, workdayDraft = false, saveDecision, refresh, canLeave, recruiter}: {
  canLeave?: Ref<() => boolean>; recruiter?: Lookup;
  card: Card; live: boolean; workdayDraft?: boolean; saveDecision: (body: object) => Promise<void>; refresh: () => Promise<void>
}) {
  const [isLetter, setIsLetter] = useState(false);
  const [openedLetter, setOpenedLetter] = useState(false);
  const article = useRef<HTMLElement>(null);
  const [edits, setEdits] = useState<Record<string,Value>>({});
  const [confirmed, setConfirmed] = useState<Set<string>>(new Set());
  const [names, setNames] = useState<Record<string,string>>({});
  const [editedLetter, setLetter] = useState<string>();
  const letter = editedLetter ?? card.letter ?? '';
  const [skipping, setSkipping] = useState(false);
  const [saving, setSaving] = useState(false);
  const [drafting, setDrafting] = useState(false);
  const [factBusy, setFactBusy] = useState(false);
  const busy = saving || drafting || factBusy;
  const [panel, setPanel] = useState<'answers'|'missing'|'posting'>();
  const [reason, setReason] = useState('');
  function toggle(name: NonNullable<typeof panel>) {
    if (!factBusy && !skipping) {
      setPanel(panel === name ? undefined : name);
      setIsLetter(false);
    }
  }
  const lock = useRef(false);
  const [error, setError] = useState('');
  const editRef = useRef<HTMLTextAreaElement>(null);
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
  const confirmations = new Set(card.confirmation_ids);
  const {pending, summary, sensitiveMissing} = reviewSummary(fields, values, card, confirmed);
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
      const confirmed_fields = [...confirmed];
      await saveDecision({action, version:card.version, edits, letter: letter !== (card.letter ?? '') ? letter : undefined,
        anyway, note, live, remember:false, reviewed_answers,
        confirmed_fields:confirmed_fields.length ? confirmed_fields : undefined,
        reviewed_snapshot:approving ? card.review_snapshot : undefined});
    });
  }
  const dirty = letter !== (card.letter ?? '') || Object.keys(edits).length > 0;
  useImperativeHandle(canLeave, () => () => !busy && (!dirty || window.confirm('Discard unsaved edits to this card?')));
  const unanswered = questions.filter(f => !values[f.id] ||
    (!Object.hasOwn(edits,f.id) && card.answers?.[f.id]?.source === 'choice proposal'));
  const missing = new Set(summary.missing.map(f => f.alternative_group || f.id)).size;
  const answerLabel = summary.filled + (summary.filled === 1 ? ' answer drafted' : ' answers drafted');
  const missingLabel = missing ? missing + (missing === 1 ? ' missing fact' : ' missing facts')
    : unanswered.length ? unanswered.length + ' to review' : 'No missing facts';
  const needsDraft = card.draft_pending && !dirty;
  function approve() {
    if (needsDraft) {
      void perform(async () => {
        setDrafting(true);
        try {
          const result = await api<{retry_at?: string}>(`/apply-deck/${card.finder_id}/draft-answers`, {method:'POST'});
          if (result.retry_at) {
            setError('Provider limit reached. Retrying automatically at ' + new Date(result.retry_at).toLocaleString());
          } else {
            await refresh();
          }
        } finally {
          setDrafting(false);
        }
      });
      return;
    }
    if (summary.missing.length) {
      setIsLetter(false);
      setPanel(dirty || waiting || sensitiveMissing ? 'answers' : 'missing');
      return;
    }
    if (live && showLetter && card.letter_needs_review && !openedLetter) {
      editLetter();
      return;
    }
    if (live && questions.length && (panel !== 'answers' || isLetter)) {
      setIsLetter(false);
      setPanel('answers');
      return;
    }
    void decide(waiting ? 'save' : 'accept');
  }
  function editLetter() {
    if (!showLetter) return;
    setPanel('answers');
    setOpenedLetter(true);
    setIsLetter(true);
    requestAnimationFrame(() => editRef.current?.focus());
  }
  useEffect(() => {
    function key(e:KeyboardEvent) {
      const target = e.target;
      const bounds = article.current?.getBoundingClientRect();
      if (e.repeat || e.altKey || e.shiftKey || e.ctrlKey || e.metaKey || e.isComposing || factBusy ||
          (target instanceof HTMLElement && target.closest('input,textarea,select,[contenteditable=true],dialog'))) return;
      if (e.key === 'Escape') {
        if (skipping) setSkipping(false);
        else if (panel) {setPanel(undefined); article.current?.focus();}
        return;
      }
      if (!bounds || bounds.bottom <= 0 || bounds.top >= window.innerHeight || busy || skipping) return;
      switch (e.key.toLowerCase()) {
        case 'y': if (!requiresLive && (needsDraft || !panel || !summary.missing.length)) {e.preventDefault(); approve();} break;
        case 'e': if (showLetter) {e.preventDefault(); editLetter();} break;
        case 'n': e.preventDefault(); void decide('reject',false,reason); break;
        case 'm': e.preventDefault(); toggle('missing'); break;
        case 'a': e.preventDefault(); toggle('answers'); break;
        case 'j': e.preventDefault(); toggle('posting'); break;
      }
    }
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  });
  function change(id: string, value: Value, confirm = false) {
    if (confirmations.has(id)) {
      setConfirmed(prev => {
        const next = new Set(prev);
        if (confirm) next.add(id);
        else next.delete(id);
        return next;
      });
    }
    setEdits(prev => ({...prev, [id]:value}));
  }
  return <article data-career-screen tabIndex={-1} ref={article} className="graphite-card" aria-busy={busy}>
    <DossierHeader job={card.job}/>
    {drafting && <p className="review-note" role="status">Drafting answers from your profile and résumé…</p>}
    {waiting && <p className="review-note">Your application tab is open. Answer here to continue.</p>}
    {publicWorkday && <p className="review-note">Workday questions open after Yes{requiresLive && ' · Enable live submission to continue'}</p>}
    <div className="dossier-body">
      <div aria-hidden={!!panel} inert={!!panel}>
        <Dossier job={card.job}/>
        {recruiter && <RecruiterContacts lookup={recruiter} />}
        {!card.job.required_skills?.length && !card.job.preferred_skills?.length && !publicWorkday && !waiting &&
          <section className="dossier-row next-step">
            <h2 className="g-label">Next step</h2>
            <p>{needsDraft ? 'Choose Yes to draft answers for your review.' :
              summary.missing.length ? 'Choose Yes to review the questions that still need answers.' :
              live ? 'Check your answers before approving this application.' :
              'Choose Yes to fill the form without submitting it.'} Choose No to skip this job.</p>
          </section>}
      </div>
      {panel && <div className="dossier-panel" key={panel}>
        <header className="g-label">
          <Button autoFocus disabled={factBusy} onClick={() => {toggle(panel); article.current?.focus();}}>
            ← Back to job <kbd>Esc</kbd>
          </Button>
          <span className={panel}>{panel === 'answers' ? answerLabel : panel === 'missing' ? '! ' + missingLabel : 'Full posting'}</span>
        </header>
        {panel === 'posting' ? <Posting card={card}/> : panel === 'missing' ?
          <>
          {dirty && <p className="review-note">Save your edits in Answers before adding a reusable fact.</p>}
          <CardFacts finderId={card.finder_id} version={card.version} refresh={refresh} disabled={busy || dirty}
            onBusy={setFactBusy} openAnswers={() => setPanel('answers')}/></> :
          <section className="graphite-proposal" aria-label="Proposed application">
        {publicWorkday && !isLetter ? <div className="graphite-question">
          <h2>Workday questions open after Yes</h2>
          {requiresLive && <p>Enable live submission to start this Workday application.</p>}
          <p>Yes opens the employer form and fills it with your profile and resume. Any question that needs you returns at the end of this stack.</p>
        </div> : isLetter ? <div className="graphite-question">
          <h2>Cover letter</h2>
          <fieldset className="graphite-answer" disabled={busy}>
            <textarea ref={editRef} id="letter" rows={6} aria-label="Cover letter" value={letter}
              onChange={e => setLetter(e.target.value)}/>
          </fieldset>
          {!publicWorkday && !letterFields.length && <p className="graphite-detail">This form has no cover letter field. Only the application answers will be filled.</p>}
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
              {pending.has(field.id) && values[field.id] &&
                <button type="button" onClick={() => change(field.id, values[field.id], true)}>Confirm this answer</button>}
            </fieldset>
            <AnswerNotes answer={card.answers?.[field.id]} changed={Object.hasOwn(edits, field.id)}/>
          </div>)}
        </div> : <div className="graphite-question"><h2>No questions need your answer</h2></div>}
        <aside className="graphite-tools" aria-label="Application actions">
          {!isLetter && fields.filter(f => !reviewIds.has(f.id) && values[f.id]).map(f =>
            <div className="saved-answer" key={f.id}><span>{f.label || f.id}</span>
              <span>{card.attachments?.[String(values[f.id])] || [values[f.id]].flat().map(v =>
                f.options.find(o => o.value === v)?.label ?? v).join(', ')}</span></div>)}
          {card.flags?.map(flag => <p key={flag}>{flag}</p>)}
        </aside>
          <div className="graphite-extra-actions">
            {showLetter && <button disabled={busy} onClick={editLetter}>Edit cover letter <kbd>E</kbd></button>}
            {isLetter && <Button disabled={busy} onClick={() => setIsLetter(false)}>Back to questions</Button>}
            {dirty && !waiting && <button disabled={busy} onClick={() => decide('save')}>Save edits</button>}
            {!waiting && !live && !sensitiveMissing && !!summary.missing.length && <button disabled={busy} onClick={() => decide('accept', true)}>Yes, with missing answers</button>}
            <Button disabled={busy || skipping} onClick={() => setSkipping(true)}>Skip with reason</Button>
          </div>
      </section>}
      </div>}
    </div>
    <div className="dossier-util">
      <Button aria-pressed={panel === 'answers'} onClick={() => toggle('answers')}>
        <i/>{answerLabel} <b>✓</b><kbd>A</kbd></Button>
      <Button aria-pressed={panel === 'missing'} onClick={() => toggle('missing')}>
        <i/>{missingLabel}<kbd>M</kbd></Button>
      <Button aria-pressed={panel === 'posting'} onClick={() => toggle('posting')}>Full posting ↗ <kbd>J</kbd></Button>
    </div>
    <footer className="graphite-decision">
      {error && <p role="alert">{error}</p>}
      {skipping ? <SkipReason busy={busy} onSave={note => decide('reject',false,note)} onCancel={() => setSkipping(false)}/> :
        <div className="graphite-buttons">
          <Button disabled={busy} onClick={() => decide('reject',false,reason)}>No <kbd aria-hidden="true">N</kbd></Button>
          <div className="decision-reasons" role="group" aria-label="Skip reason">
            <span>Skip reason:</span>
            {Object.entries({Comp:'Salary', Location:'Location', Scope:'Not interested in role', 'Too senior':'Too senior', 'Not a fit':'Bad fit'}).map(([label,note]) =>
              <Button key={label} disabled={busy} aria-pressed={reason === note}
                onClick={() => setReason(reason === note ? '' : note)}>{label}</Button>)}
          </div>
          {waiting && <button disabled={busy} onClick={() => decide('later')}>Answer later</button>}
          <Button className="graphite-yes" disabled={busy || requiresLive || (!needsDraft && !!panel && !!summary.missing.length)} data-agent-confirm={live || waiting ? "Continue a live application" : undefined} onClick={approve}>
            {needsDraft ? 'Yes, draft answers' : waiting ? 'Continue application' : live ? 'Yes — Apply' : 'Yes, fill only'} <kbd aria-hidden="true">Y</kbd></Button>
        </div>}
    </footer>
  </article>;
}

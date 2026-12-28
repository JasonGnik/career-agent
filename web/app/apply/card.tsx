'use client';
import { Button } from '@ui-sdk/react/button';
import { useEffect, useId, useImperativeHandle, useLayoutEffect, useRef, useState, type Ref } from 'react';
import { accountUrl, api } from '../api';
import { DraftButton } from '../interview/missing-fact';
import { Dossier, DossierHeader } from './dossier';
import { QuestionInstructions } from './question-instructions';
import { Posting } from './posting';
import type { RecruiterControls } from '../recruiters/contacts';
import { useAnswerPreparation } from './answer-preparation';
import { companySiteLink } from './company-site';
import { fieldSummary, hasValue, sourceLabel, type Answer, type Card, type Field, type Value } from './state';

function WrittenAnswer({ref, ...props}: React.ComponentProps<'textarea'> & {ref?: React.RefObject<HTMLTextAreaElement | null>}) {
  const local = useRef<HTMLTextAreaElement>(null);
  const editor = ref ?? local;
  useLayoutEffect(() => {
    if (CSS.supports('field-sizing', 'content')) return;
    const element = editor.current!;
    function fit() {
      element.style.height = 'auto';
      element.style.height = element.scrollHeight + 'px';
    }
    fit();
    const observer = new ResizeObserver(fit);
    observer.observe(element);
    return () => observer.disconnect();
  }, [editor, props.value]);
  return <textarea {...props} ref={editor}/>;
}

export function AnswerInput({field, value, change, upload, filename}: {
  field: Field; value: Value; change: (v: Value) => void; upload?: (file: File) => void; filename?: string
}) {
  const choicesId = useId();
  const id = 'question-' + field.id;
  const required = field.required && !field.alternative_group ? true : undefined;
  if (field.type === 'file') return <><input id={id} aria-label={field.label || field.id} aria-required={required} type="file" accept={field.upload_accept || 'application/pdf'} onChange={e => {
    if (e.target.files?.[0]) upload?.(e.target.files[0]);
  }}/>{filename && <small>{filename}</small>}</>;
  if (field.raw_type === 'prompt') return <><input id={id} aria-label={field.label} aria-required={required} list={choicesId}
    value={typeof value === 'string' ? value : ''} onChange={e => change(e.target.value)}/>
    <datalist id={choicesId}>{field.options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}</datalist></>;
  if (field.type === 'unsupported') return <p>Complete this control on the employer form.</p>;
  if (field.type === 'multi_select') {
    const selected = new Set(Array.isArray(value) ? value : []);
    return <div className="graphite-choices" role="group" aria-label={field.label || field.id}>
      {field.options.map((option, index) => <label key={option.value} className="graphite-check">
        <input type="checkbox" id={index === 0 ? id : undefined} value={option.value}
          aria-required={field.options.length === 1 ? required : undefined} checked={selected.has(option.value)}
          onChange={e => change(field.options.filter(o => o.value === option.value
            ? e.target.checked : selected.has(o.value)).map(o => o.value))}/>
        {option.label}
      </label>)}
    </div>;
  }
  if (field.type === 'boolean' || field.type === 'single_select') {
    const options = field.type === 'boolean' ? ['Yes','No'].map(v => ({value:v,label:v})) : field.options;
    return <select id={id} aria-label={field.label || field.id} aria-required={required}
      value={value ?? ''} onChange={e => change(e.target.value)}>
      <option value="">Choose an answer</option>
      {options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
    </select>;
  }
  const props = {id, 'aria-label': field.label || field.id, 'aria-required': required, value: typeof value === 'string' ? value : '', onChange:(e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => change(e.target.value)};
  if (field.type === 'textarea') return <WrittenAnswer rows={3} {...props}/>;
  if (field.type === 'text') return <WrittenAnswer rows={props.value.length > 80 ? 3 : 1} {...props}
    onChange={e => change(e.target.value.replace(/\n/g, ' '))}/>;
  return <input type={field.type === 'phone' ? 'tel' : ['number','email','url'].includes(field.type) ? field.type : 'text'} {...props}/>;
}

function AnswerNotes({answer, changed, file}: {answer?: Answer; changed: boolean; file: boolean}) {
  const reason = answer?.reason === 'No matching candidate fact or saved answer.' ? '' : answer?.reason;
  if (file && !changed && (!answer?.value || answer.value === 'writing_sample' || answer.value === 'work_sample')) {
    return <p className="graphite-detail">{reason}</p>;
  }
  if (!changed && !hasValue(answer?.value) && answer?.needs_review && reason) {
    return <p className="graphite-detail">{reason}</p>;
  }
  const reviewReason = ['choice proposal', 'export status proposal', 'export follow-up proposal',
    'acknowledgement proposal'].includes(answer?.source ?? '');
  if (reviewReason && !changed && !answer?.evidence?.length) return <p className="graphite-detail">{reason}</p>;
  const draft = answer?.source === 'review draft' || answer?.source === 'required draft';
  const hint = draft && !changed && reason && reason !== 'Check this suggested answer before applying.'
    ? <p className="graphite-detail">{reason}</p> : null;
  if (changed && !answer?.evidence?.length && (draft || !reason)) return <p className="draft-note">Your edit</p>;
  if (!changed && !answer?.evidence?.length) {
    if (draft && hasValue(answer.value)) return <>{hint}<p className="draft-note">{sourceLabel(answer)}</p></>;
    if (!reason) return null;
  }
  return <>{hint}<details className="graphite-source">
    <summary>{changed ? 'Your edit' : answer?.value ? sourceLabel(answer) : 'Review notes'}</summary>
    {answer?.evidence?.map((item,i) => <div key={i}>
      {item.source_url?.startsWith('https://') ? <a href={item.source_url}>{item.source_ref || 'Source'}</a> :
        (item.source_kind || item.source_ref) && <small>{[item.source_kind, item.source_ref].filter(Boolean).join(' · ')}</small>}
      {item.quote && <blockquote>{item.quote}</blockquote>}
      {!item.quote && (item.finder_id || item.id) && <p>{item.finder_id ? 'Approved on Finder job ' + item.finder_id : item.id}</p>}
    </div>)}
    {!draft && reason && <p className="graphite-detail">{reason}</p>}
  </details></>;
}

export function ApplyCard({card, live, workdayDraft = false, saveDecision, refresh, canLeave, recruiterControls, onEngage}: {
  canLeave?: Ref<() => boolean>; recruiterControls: RecruiterControls;
  onEngage?: () => void;
  card: Card; live: boolean; workdayDraft?: boolean; saveDecision: (body: object) => Promise<void>; refresh: () => Promise<void>
}) {
  const [isLetter, setIsLetter] = useState(false);
  const article = useRef<HTMLElement>(null);
  const [edits, setEdits] = useState<Record<string,Value>>({});
  const [editing, setEditing] = useState<Set<string>>(new Set());
  const [names, setNames] = useState<Record<string,string>>({});
  const [editedLetter, setLetter] = useState<string>();
  const letter = editedLetter ?? card.letter ?? '';
  const [skipping, setSkipping] = useState(false);
  const [saving, setSaving] = useState(false);
  const [factBusy, setFactBusy] = useState(false);
  const busy = saving || factBusy;
  const returned = card.partial_fill_supported && card.status === 'needs_you' && card.readback?.some(f => f.status === 'filled');
  const [panel, setPanel] = useState<'answers'|'review'|'posting'|undefined>(returned ? 'review' : undefined);
  function toggle(name: NonNullable<typeof panel>) {
    if (!factBusy) {
      setSkipping(false);
      setPanel(panel === name ? undefined : name);
      setIsLetter(false);
    }
  }
  const lock = useRef(false);
  const [error, setError] = useState('');
  const editRef = useRef<HTMLTextAreaElement>(null);
  const fields = card.form?.fields.filter(f => f.type !== 'hidden') ?? [];
  const waiting = card.status === 'awaiting_answer';
  const dealbreakers = card.flags?.filter(flag => flag.startsWith('Possible dealbreaker'));
  const publicWorkday = card.job.ats === 'workday' && !fields.length;
  const accountGate = fields[0]?.id === 'candidate_email';
  const employerDraft = accountGate || (publicWorkday && workdayDraft);
  const requiresLive = publicWorkday && !live && !workdayDraft && !card.offline;
  const letterFields = fields.filter(f => card.letter_field_ids?.includes(f.id) ?? (['file','text','textarea'].includes(f.type)
    && /cover[\s_-]*letter/i.test(f.label + ' ' + f.name)
    && !card.answers?.[f.id]?.reason.includes('personal acknowledgement'))).map(f => f.id);
  function attachmentName(field: Field) {
    const value = values[field.id];
    if (field.type !== 'file' || typeof value !== 'string') return;
    if (value === 'work_sample') return 'Selected projects · PDF generated on approval';
    if (value === 'writing_sample') return 'Writing sample · PDF generated on approval';
    if (value === 'resume' && card.resume_source_name) return card.resume_source_name;
    if (value === 'cover_letter') return 'Cover letter';
    const name = card.attachments?.[value];
    if (field.upload_accept && name) return 'Saved recording · ' + name.split('.').pop()?.toUpperCase();
    return name;
  }
  function savedValue(field: Field, value = values[field.id]) {
    if (letterFields.includes(field.id) && card.letter_mode) {
      if (!hasValue(value)) return <span>Optional · Left blank</span>;
      if (field.type === 'file' && value === 'cover_letter' && card.letter_mode !== 'none') {
        if (card.letter_mode === 'text') return <details className="letter-preview">
          <summary>Your text · PDF · Preview</summary>{letter}
        </details>;
        return <>
          <span>{card.letter_mode === 'blank' ? 'Blank page · PDF' : 'Original PDF'}</span>
          <a href={accountUrl('/apply-deck/letter-policy/pdf')} download="cover-letter.pdf">Download PDF</a>
        </>;
      }
    }
    return <span title={field.type === 'file' && value === 'resume' ? card.attachments?.resume : undefined}>
      {attachmentName(field) || [value].flat().map(v => field.options.find(o => o.value === v)?.label ?? v).join(', ')}
    </span>;
  }
  const showLetter = !card.letter_mode && letterFields.length > 0;
  const saved = Object.fromEntries(Object.entries(card.answers ?? {}).map(([k,a]) => [k,a.value]));
  const personal = new Set(card.personal_choice_ids);
  for (const id of personal) saved[id] = null;
  const values = {...saved, ...edits};
  if (letter !== (card.letter ?? '')) {
    for (const f of fields) {
      if (letterFields.includes(f.id) && !Object.hasOwn(edits,f.id)) {
        values[f.id] = letter.trim() ? (f.type === 'file' ? 'cover_letter' : letter.trim()) : null;
      }
    }
  }
  const missing = new Set(card.missing?.flat());
  const incomplete = fields.filter(f => missing.has(f.id) && hasValue(saved[f.id]) &&
    (f.type === 'text' || f.type === 'textarea'));
  const completed = {...values};
  for (const {id} of incomplete) {
    if (String(values[id]).trim() === saved[id]) completed[id] = null;
    saved[id] = null;
  }
  const summary = fieldSummary(fields, completed);
  const eligibility = new Set(card.eligibility_handoffs);
  const personalMissing = summary.missing.find(f => personal.has(f.id));
  const detailMissing = summary.missing.find(f => incomplete.includes(f));
  const missingAnswer = personalMissing ?? detailMissing ?? summary.missing.find(f => !eligibility.has(f.id));
  const reviewIds = new Set([...(card.review_question_ids ?? []), ...personal, ...eligibility]);
  for (const field of fields) {
    const answer = card.answers?.[field.id];
    if (!field.required && !field.survey && !field.alternative_group && !letterFields.includes(field.id) &&
        field.type !== 'unsupported' && answer?.needs_review && !hasValue(answer.value)) {
      reviewIds.add(field.id);
    }
  }
  const partial = !personalMissing && !detailMissing && card.partial_fill_supported &&
    !waiting && summary.filled > 0 && summary.missing.length > 0;
  const outstanding = card.partial_fill_supported ? fieldSummary(fields, saved).missing : [];
  for (const field of outstanding) reviewIds.add(field.id);
  const questions = fields.filter(f => reviewIds.has(f.id));
  function priority(f: Field) {
    const answer = card.answers?.[f.id];
    if (f.required && !hasValue(saved[f.id])) return 0;
    if (f.type === 'textarea' || answer?.source === 'review draft') return 1;
    return 2;
  }
  const flagged = returned ? questions.filter(f => outstanding.includes(f) || personal.has(f.id)) :
    questions.filter(f => personal.has(f.id) || card.answers?.[f.id]?.needs_review ||
    !hasValue(card.answers?.[f.id]?.value) || summary.missing.includes(f)).sort((a,b) => priority(a) - priority(b));
  const needsReview = (f: Field) => summary.missing.includes(f) ||
    flagged.includes(f) && !Object.hasOwn(edits, f.id);
  const reviewCount = flagged.filter(needsReview).length;
  const orderedQuestions = panel === 'review' ? flagged :
    [...flagged, ...questions.filter(f => !flagged.includes(f))];
  function skip() {
    if (skipping) void decide('reject');
    else setSkipping(true);
  }
  async function perform(fn:()=>Promise<void>) {
    if (lock.current) return;
    lock.current = true; setSaving(true); setError('');
    try { await fn(); } catch (e) {setError(e instanceof Error ? e.message : 'Could not save this card.');}
    finally {lock.current = false; setSaving(false);}
  }
  function decide(action: 'accept'|'reject'|'save'|'later', anyway=false, note='') {
    return perform(async () => {
      const approving = action === 'accept' || waiting && action === 'save';
      const reviewed_answers = approving && card.review_question_ids
        ? Object.fromEntries(card.review_question_ids.map(id => [id, card.answers?.[id]?.value ?? null])) : undefined;
      await saveDecision({action, version:card.version, edits, letter: letter !== (card.letter ?? '') ? letter : undefined,
        anyway, note, live, remember:false, reviewed_answers,
        reviewed_snapshot:approving ? card.review_snapshot : undefined});
    });
  }
  const dirty = letter !== (card.letter ?? '') || Object.keys(edits).length > 0;
  useImperativeHandle(canLeave, () => () => !busy && (!dirty || window.confirm('Discard unsaved edits to this card?')));
  const preparation = useAnswerPreparation(card.draft_pending && !dirty ? card.finder_id : undefined);
  const preparingAnswers = !!card.draft_pending && !dirty && preparation !== 'complete' && preparation !== 'failed';
  useEffect(() => {
    if (preparation === 'complete') void refresh();
  }, [preparation, refresh]);
  const canApprove = !busy && !requiresLive && (!preparingAnswers || panel === 'answers') &&
    (!missingAnswer || !panel || panel === 'posting' || isLetter);
  function approve() {
    if (partial) {
      void decide('accept');
      return;
    }
    setSkipping(false);
    if (missingAnswer) {
      toggle('review');
      return;
    }
    void decide(waiting ? 'save' : 'accept');
  }
  const canDecide = partial ? !busy && !preparingAnswers : canApprove;
  function editLetter() {
    if (!showLetter) return;
    setPanel('answers');
    setIsLetter(true);
    requestAnimationFrame(() => editRef.current?.focus());
  }
  useEffect(() => {
    function key(e:KeyboardEvent) {
      const target = e.target;
      const bounds = article.current?.getBoundingClientRect();
      if (article.current?.closest('[inert]') || e.repeat || e.altKey || e.shiftKey || e.ctrlKey || e.metaKey || e.isComposing || factBusy ||
          document.querySelector('dialog[open]') ||
          (target instanceof HTMLElement && target.closest('input,textarea,select,[contenteditable=true]'))) return;
      if (e.key === 'Escape') {
        if (skipping) setSkipping(false);
        else if (panel) {setPanel(undefined); article.current?.focus();}
        return;
      }
      if (!bounds || bounds.bottom <= 0 || bounds.top >= window.innerHeight || busy || (skipping && e.key.toLowerCase() !== 'n')) return;
      switch (e.key.toLowerCase()) {
        case 'y': if (canDecide) {e.preventDefault(); approve();} break;
        case 'e': if (showLetter) {e.preventDefault(); editLetter();} break;
        case 'n': e.preventDefault(); skip(); break;
        case 'm': if (reviewCount || panel === 'review') {e.preventDefault(); toggle('review');} break;
        case 'a': e.preventDefault(); toggle('answers'); break;
        case 'j': e.preventDefault(); toggle('posting'); break;
      }
    }
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  });
  function change(id: string, value: Value) {
    setEdits(prev => ({...prev, [id]:value}));
  }
  function answerInput(field: Field) {
    return <AnswerInput field={field} value={values[field.id]}
      filename={names[field.id] || attachmentName(field)} change={value => change(field.id, value)}
      upload={file => void perform(async () => {
        const data = new FormData(); data.append('file',file);
        const result = await api<{token:string}>(`/apply-deck/${card.finder_id}/attachment?field=${encodeURIComponent(field.id)}`,{method:'POST',body:data});
        change(field.id, result.token); setNames(prev => ({...prev,[field.id]:file.name}));
      })}/>;
  }
  function questionLabel(field: Field) {
    const title = field.label || (field.options.length === 1 ? 'Employer acknowledgement' : field.id);
    return field.type === 'multi_select' ? title : <label htmlFor={'question-' + field.id}>{title}</label>;
  }
  return <article data-career-screen tabIndex={-1} ref={article} className="graphite-card" aria-busy={busy}
    onPointerDownCapture={onEngage} onFocusCapture={event => {
      if (event.target !== event.currentTarget) onEngage?.();
    }}>
    <DossierHeader job={card.job}/>
    {fields.some(f => eligibility.has(f.id) && !hasValue(values[f.id])) &&
      <p className="review-note">We left eligibility choices blank because your profile doesn’t answer them. Yes fills the rest. Review these choices before submitting.</p>}
    {dealbreakers?.map(flag => <p className="review-note" key={flag}>{flag}</p>)}
    {!preparingAnswers && missingAnswer && <p className="review-note" role="status">
      Needs review. The employer requires an answer to “{missingAnswer.label || missingAnswer.id}”. {companySiteLink(card)}
    </p>}
    {preparingAnswers && <p className="review-note" role="status">Preparing application answers…</p>}
    {preparation === 'failed' && <p className="review-note" role="alert">Answers couldn’t be prepared. You can enter them now.</p>}
    {partial && <p className="review-note">
      {returned ? 'We checked the filled answers. Nothing was submitted.' :
        'Yes fills and checks the available answers. It leaves missing answers blank and won’t submit.'}
    </p>}
    {waiting && <p className="review-note">Your application tab is open. Answer here to continue.</p>}
    {employerDraft && <p className="review-note">Yes opens the employer site and may create a candidate account or save a draft. You review the application before submission.</p>}
    {publicWorkday && !employerDraft && <p className="review-note">{requiresLive ? 'This Workday form requires a live application.' : 'Workday questions open after Yes'}</p>}
    <div className="dossier-body">
      <div className="job-overview">
        <Dossier job={card.job}/>
      </div>
      {panel && <div className="dossier-panel" key={panel}>
        <header className="g-label">
          <Button autoFocus disabled={factBusy} onClick={() => {toggle(panel); article.current?.focus();}}>
            ← Back to job <kbd>Esc</kbd>
          </Button>
          <span className={panel === 'review' ? 'missing-facts' : undefined}>{panel === 'answers' ? 'Application answers' :
            panel === 'review' ? `Needs review · ${reviewCount}` : 'Job posting'}</span>
        </header>
        {panel === 'posting' ? <Posting card={card}/> :
          <section className="graphite-proposal" aria-label="Proposed application">
        {publicWorkday && !isLetter ? <div className="graphite-question">
          {requiresLive ? <>
            <h2>This Workday form requires a live application</h2>
            <p>You can read the posting or move to the next card. Enabling real applications in Settings lets Yes send an application.</p>
          </> : <>
            <h2>Workday questions open after Yes</h2>
            <p>Yes opens the employer form and fills it with your profile and resume. Any question that needs you returns at the end of this stack.</p>
          </>}
        </div> : isLetter ? <div className="graphite-question">
          <h2>Cover letter</h2>
          <fieldset className="graphite-answer" disabled={busy}>
            <WrittenAnswer ref={editRef} id="letter" rows={6} aria-label="Cover letter" value={letter}
              onChange={e => setLetter(e.target.value)}/>
          </fieldset>
        </div> : orderedQuestions.length ? <div className="graphite-questions">
          {orderedQuestions.map(field => <div className="graphite-question-item" key={field.id} data-review={needsReview(field)}>
            {flagged.includes(field) && <div className="answer-status">
              {!needsReview(field) ? 'Edited' :
                personal.has(field.id) ? 'Your choice · This application only' :
                hasValue(values[field.id]) ? 'Review draft' : eligibility.has(field.id) ? 'Eligibility · Needs review' :
                  field.required ? 'Needs an answer' : 'Optional · Blank'}
            </div>}
            <h2>{questionLabel(field)}
              {field.required && <small>Required</small>}
            </h2>
            {field.description && <QuestionInstructions description={field.description}/>}
            {field.required && personal.has(field.id) && needsReview(field) && hasValue(card.answers?.[field.id]?.value) &&
              <p className="graphite-detail personal-draft">Suggested answer · {savedValue(field, card.answers?.[field.id]?.value)}</p>}
            {(field.upload_accept || card.answers?.[field.id]?.source !== 'recording required') && <fieldset className="graphite-answer" disabled={busy}>
              {answerInput(field)}
              {!personal.has(field.id) && card.note_draft_ids?.includes(field.id) && <DraftButton finderId={card.finder_id} version={card.version}
                fieldId={field.id} notes={String(edits[field.id] ?? '')} onBusy={setFactBusy}
                onChange={text => change(field.id, text)}/>}
            </fieldset>}
            {!personal.has(field.id) && <AnswerNotes file={field.type === 'file'}
              answer={card.answers?.[field.id]} changed={Object.hasOwn(edits, field.id)}/>}
          </div>)}
        </div> : <div className="graphite-question"><h2>No questions need your answer</h2></div>}
        <aside className="graphite-tools" aria-label="Application actions">
          {!isLetter && panel === 'answers' && fields.filter(f => !reviewIds.has(f.id) &&
            (hasValue(card.answers?.[f.id]?.value) || card.letter_mode && letterFields.includes(f.id) && !f.required)).map(f =>
            editing.has(f.id) ? <div className="graphite-question-item" key={f.id}>
              <h2>{questionLabel(f)}</h2>
              <fieldset className="graphite-answer" disabled={busy}>
                {answerInput(f)}
              </fieldset>
            </div> :
            <div className="saved-answer" key={f.id}><div>{f.label || f.id}
              {f.description && <QuestionInstructions description={f.description}/>}</div>
              {savedValue(f)}
              {['text','textarea','date','url','email','phone','number','file','boolean','single_select','multi_select'].includes(f.type) &&
                !letterFields.includes(f.id) && <button type="button" disabled={busy}
                aria-label={'Edit ' + (f.label || f.id)} onClick={() => {
                  setEditing(prev => new Set(prev).add(f.id));
                  requestAnimationFrame(() => document.getElementById('question-' + f.id)?.focus());
                }}>Edit</button>}</div>)}
          {card.flags?.filter(flag => !dealbreakers?.includes(flag) && (letterFields.length || !flag.startsWith('Cover letter')))
            .map(flag => <p key={flag}>{flag}</p>)}
        </aside>
          <div className="graphite-extra-actions">
            {showLetter && <button disabled={busy} onClick={editLetter}>Edit cover letter <kbd>E</kbd></button>}
            {isLetter && <Button disabled={busy} onClick={() => setIsLetter(false)}>Back to questions</Button>}
            {dirty && !waiting && <button disabled={busy} onClick={() => decide('save')}>Save edits</button>}
            {!waiting && !live && !personalMissing && missingAnswer && <button disabled={busy} onClick={() => decide('accept', true)}>Preview with blanks</button>}
          </div>
      </section>}
      </div>}
    </div>
    <div className="dossier-util">
      <Button data-command="Application answers" aria-pressed={panel === 'answers'} onClick={() => toggle('answers')}>
        Application answers <kbd aria-hidden="true">A</kbd>
      </Button>
      <Button className={reviewCount ? 'missing-facts' : undefined} data-command="Needs review" aria-pressed={panel === 'review'}
        disabled={!reviewCount && panel !== 'review'} onClick={() => toggle('review')}>
        Needs review · {reviewCount} <kbd aria-hidden="true">M</kbd>
      </Button>
      <Button data-command="Job posting" aria-pressed={panel === 'posting'} onClick={() => toggle('posting')}>Job posting <kbd aria-hidden="true">J</kbd></Button>
    </div>
    <footer className="graphite-decision">
      {recruiterControls({id: 'finder-' + card.finder_id, job: card.job})}
      {error && <p role="alert">{error}</p>}
      <div className="graphite-buttons">
        <Button disabled={busy} aria-expanded={skipping}
          title={skipping ? 'Press No again to skip without a reason' : undefined} onClick={skip}>No <kbd aria-hidden="true">N</kbd></Button>
        {skipping && <div className="skip-chips" role="group" aria-label="Choose a reason or press No again to skip">
          {['Salary', 'Location', 'Too senior', 'Bad fit'].map(reason =>
            <button key={reason} disabled={busy} onClick={() => decide('reject', false, reason)}>{reason}</button>)}
        </div>}
        {waiting && <button disabled={busy} onClick={() => decide('later')}>Answer later</button>}
        <Button className="graphite-yes" disabled={!canDecide} data-agent-confirm={live || waiting ? "Continue a live application" : undefined} onClick={approve}>
          {requiresLive ? 'Dry run unavailable' : <>
            {waiting ? 'Continue application' : partial ? 'Yes — Fill only' : employerDraft ? 'Yes — Save draft' : live ? 'Yes — Apply' : 'Yes — Dry run'} <kbd aria-hidden="true">Y</kbd>
          </>}
        </Button>
      </div>
    </footer>
  </article>;
}

import { useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, Check, Clipboard, Upload } from 'lucide-react';
import { api } from '../api';
import { InterviewCost, type Intake } from './intake-fields';

export function Interview({ data, update }: { data: Intake; update: (data: Intake) => void }) {
  const { question, answers, model, resume_name } = data;
  const [answer, setAnswer] = useState('');
  const [paste, setPaste] = useState(false);
  const [resume, setResume] = useState('');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const input = useRef<HTMLTextAreaElement>(null);
  const last = question && question.index === question.total;

  async function submit(action: File | { answer: string } | { back: true }) {
    if (busy) return;
    const upload = action instanceof File;
    const body = new FormData();
    if (upload) {
      if (!action.size || action.size > 5_000_000) return setError('Choose a nonempty résumé up to 5 MB.');
      body.append('file', action);
    }
    setError('');
    setBusy(upload ? 'Reading résumé…' : 'answer' in action && last ? 'Checking your profile for gaps…' : 'Saving…');
    try {
      const next = await api<Intake>(upload ? '/profile/intake/resume' : '/profile/intake', {
        method: 'POST', body: upload ? body : JSON.stringify(action),
      });
      update(next);
      if (upload) {
        setResume('');
        setPaste(false);
      } else {
        setAnswer('back' in action ? answers.at(-1)?.text ?? '' : '');
        if (!next.question) location.hash = 'review';
      }
      requestAnimationFrame(() => input.current?.focus());
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save. Try again.');
    } finally {
      setBusy('');
    }
  }

  return <section className="questions" aria-busy={!!busy}>
    <header>
      <span>{question ? (question.round > 1 ? 'Follow-up' : 'Question') + ' ' + question.index + ' of ' + question.total : 'Interview complete'}</span>
      {question && <progress max={question.total} value={question.index} aria-label="Interview progress" />}
      <InterviewCost data={data} />
    </header>
    <h1 id="question" aria-live="polite">{question?.prompt ?? (data.confirmed ? 'Your profile is saved.' : 'Your draft is ready.')}</h1>
    {question && model && <form id="reply" onSubmit={event => {
      event.preventDefault();
      if (answer.trim()) void submit({ answer: answer.trim() });
    }}>
      <textarea ref={input} aria-labelledby="question" placeholder="Type or use your own dictation tool…"
        rows={4} maxLength={16000} value={answer} onChange={event => setAnswer(event.target.value)}
        disabled={!!busy || paste} onKeyDown={event => {
          if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.nativeEvent.isComposing) {
            event.preventDefault();
            event.currentTarget.form?.requestSubmit();
          }
        }} />
    </form>}
    {!model && question && <p>To turn your answers into a profile, <a href="/settings">set up a model in Settings</a>.
      You can also fill out your profile manually for free.</p>}
    {(!answers.length || data.confirmed) && <div className="resume-input">
      {resume_name && <span><Check size={16} /> {resume_name}</span>}
      {!paste && <>
        <label><Upload size={16} /> {resume_name ? 'Replace résumé' : 'Upload résumé'}
          <input type="file" aria-label="Resume file" accept=".pdf,.docx,.txt,.md,.markdown" disabled={!!busy}
            onChange={event => {
              const file = event.target.files?.[0];
              event.target.value = '';
              if (file) void submit(file);
            }} />
        </label>
        <button type="button" disabled={!!busy} onClick={() => setPaste(true)}><Clipboard size={16} /> Paste résumé</button>
        {!resume_name && <small>PDF, DOCX, TXT or Markdown · 5 MB</small>}
      </>}
      {paste && <form onSubmit={event => {
        event.preventDefault();
        void submit(new File([resume.trim()], 'resume.txt', { type: 'text/plain' }));
      }}>
        <textarea autoFocus aria-label="Résumé text" placeholder="Paste your résumé here…" rows={6}
          value={resume} onChange={event => setResume(event.target.value)} disabled={!!busy} />
        <button className="primary-button" disabled={!!busy || !resume.trim()}>Use résumé</button>
        <button type="button" onClick={() => setPaste(false)} disabled={!!busy}>Cancel</button>
      </form>}
    </div>}
    {busy && <p role="status">{busy}</p>}
    {error && <p role="alert">{error}</p>}
    {!paste && <div className="question-actions">
      {answers.length > 0 && !data.confirmed && model && <button type="button" disabled={!!busy} onClick={() => submit({ back: true })}>
        <ArrowLeft size={16} /> Back
      </button>}
      {question && model ? <>
        <button type="button" disabled={!!busy} onClick={() => submit({ answer: 'skip' })}>Skip question</button>
        <button form="reply" className="primary-button" disabled={!!busy || !answer.trim()} aria-keyshortcuts="Control+Enter Meta+Enter">
          {last ? 'Check my answers' : 'Next'} <ArrowRight size={17} />
        </button>
      </> : !busy && <a className="primary-button" href="#review">
        {question ? 'Skip to manual' : 'Review profile'} <ArrowRight size={17} />
      </a>}
    </div>}
    {question && model && <footer>
      <small>{model} reads your résumé and answers. You’ll review everything before applying.</small>
      {!busy && <a href="#review">Skip to manual</a>}
    </footer>}
  </section>;
}

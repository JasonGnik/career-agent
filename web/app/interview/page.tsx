'use client';

import { Fragment, useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { Paperclip } from 'lucide-react';
import { api } from '../api';
import { Pip } from '../pip';
import { TopBar } from '../shell';
import type { InterviewQuestion } from '../types';
import './interview.css';

type Turn = { question: InterviewQuestion; answer: string };
type ImportKind = 'resume' | 'linkedin';

function Prompt({ question }: { question: InterviewQuestion }) {
  return <div className="interview-prompt">
    <span className="interview-avatar" aria-hidden="true"><Pip small /></span>
    <p className="interview-bubble">
      <span className="sr-only">Pip asks. </span>
      {question.needs_clarification && <strong className="interview-clarification">One detail to clarify</strong>}
      {question.prompt}
    </p>
  </div>;
}

export default function InterviewPage() {
  const router = useRouter();
  const [questions, setQuestions] = useState<InterviewQuestion[] | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState({ questionId: '', text: '' });
  const [revision, setRevision] = useState(0);
  const [loadError, setLoadError] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const saving = useRef(false);
  const transcript = useRef<HTMLDivElement>(null);
  const composer = useRef<HTMLTextAreaElement>(null);
  const refocus = useRef(false);
  const imports = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    api<InterviewQuestion[]>('/profile/interview/next?limit=100', { signal: controller.signal })
      .then(pending => {
        if (controller.signal.aborted) return;
        setQuestions(pending);
        if (pending.length === 0) router.replace('/review');
      })
      .catch((reason: Error) => {
        if (!controller.signal.aborted) setLoadError(reason.message);
      });
    return () => controller.abort();
  }, [revision, router]);

  const question = questions?.[0];
  const text = question && draft.questionId === question.id ? draft.text : '';
  const pendingIds = new Set(questions?.map(item => item.id));
  const answered = new Set(turns.map(turn => turn.question.id).filter(id => !pendingIds.has(id))).size;
  const current = answered + 1;
  const total = answered + (questions?.length ?? 0);
  // The planner returns at most 100 questions. Follow-ups can change the total.
  const capped = questions?.length === 100;
  const position = question ? `${current} of ${total}${capped ? '+' : ''}` : '';

  useEffect(() => {
    if (!questions?.length) return;
    if (transcript.current) transcript.current.scrollTop = transcript.current.scrollHeight;
    if (refocus.current) {
      composer.current?.focus({ preventScroll: true });
      refocus.current = false;
    }
  }, [questions]);

  function refresh() {
    setError('');
    setLoadError('');
    setQuestions(null);
    setRevision(value => value + 1);
  }

  async function saveAnswer() {
    if (!question || !text.trim() || saving.current) return;
    saving.current = true;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api('/profile/interview/answers', {
        method: 'POST',
        body: JSON.stringify({ question_id: question.id, answer: text }),
      });
      setTurns(previous => [...previous, { question, answer: text }]);
      setDraft({ questionId: '', text: '' });
      refocus.current = true;
      refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save your answer.');
    } finally {
      saving.current = false;
      setBusy(false);
    }
  }

  async function importFile(kind: ImportKind, file: File) {
    if (saving.current) return;
    imports.current?.close();
    setError('');
    setNotice('');
    if (file.size > 5_000_000) {
      setError('Choose a file up to 5 MB.');
      return;
    }
    saving.current = true;
    setBusy(true);
    const body = new FormData();
    body.append('file', file);
    try {
      setNotice(`Importing ${file.name}…`);
      await api(`/profile/import/${kind}`, { method: 'POST', body });
      setNotice(`Imported ${file.name}.`);
      refresh();
    } catch (reason) {
      setNotice('');
      setError(reason instanceof Error ? reason.message : 'Could not import this document.');
    } finally {
      saving.current = false;
      setBusy(false);
    }
  }

  return <>
    <TopBar context={position ? `Interview  ·  ${position}` : 'Interview'} />
    <main className="interview-screen">
      <h1 className="sr-only">Career interview</h1>
      <div className="interview-progress" role="progressbar" aria-label="Interview progress"
        aria-valuemin={0} aria-valuemax={total || 1} aria-valuenow={question ? current : undefined}
        aria-valuetext={position ? `Question ${position} in this session` : undefined}>
        <span style={{ width: question ? `${100 * current / total}%` : '0%' }} />
      </div>
      <div className="interview-stage">
        <div className="interview-transcript" ref={transcript} role="log" aria-label="Interview conversation">
          {turns.map((turn, index) => <Fragment key={index}>
            <Prompt question={turn.question} />
            <p className="interview-bubble interview-reply"><span className="sr-only">You said. </span>{turn.answer}</p>
          </Fragment>)}
          {question && <Prompt question={question} />}
        </div>
        {question && <form className="interview-compose" onSubmit={event => {
          event.preventDefault();
          void saveAnswer();
        }}>
          <div className="interview-input">
            <textarea aria-label="Your answer" rows={1} maxLength={4000} required ref={composer}
              placeholder={question.category === 'stories' ? 'A story with a number…' : 'Your answer…'}
              readOnly={busy} value={text}
              onChange={event => setDraft({ questionId: question.id, text: event.target.value })}
              onKeyDown={event => {
                if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault();
                  event.currentTarget.form?.requestSubmit();
                }
              }} />
            <button type="button" className="interview-attach" aria-label="Import a document"
              title="Import a resume or LinkedIn PDF" disabled={busy} onClick={() => imports.current?.showModal()}>
              <Paperclip size={19} aria-hidden="true" />
            </button>
          </div>
          <button type="submit" className="interview-send" disabled={busy}
            aria-label="Send answer" title="Send answer">
            <svg aria-hidden="true" width="22" height="22" viewBox="0 0 20 20">
              <path d="M2.5 10.5 17 3.5 11.2 17 9.1 11.2Z" fill="currentColor" />
            </svg>
          </button>
        </form>}
        {!question && !loadError && <p className="interview-message" role="status">
          {questions === null ? 'Loading your next question…' : 'Interview complete. Opening your review queue…'}
        </p>}
        {loadError && <div className="interview-message" role="alert">
          <p>Could not load your next question. {loadError}</p>
          <button type="button" className="interview-secondary" onClick={refresh}>Try again</button>
        </div>}
        {error && <div className="interview-message" role="alert">
          <p>{error}</p>
          <button type="button" className="interview-secondary" onClick={refresh}>Refresh questions</button>
        </div>}
        {notice && <p className="interview-message" role="status">{notice}</p>}
      </div>
      <dialog className="interview-imports" ref={imports} aria-labelledby="interview-import-heading">
        <h2 id="interview-import-heading">Import a document</h2>
        <p>Choose a file to help Pip ask about gaps in your profile.</p>
        {(['resume', 'linkedin'] as const).map(kind => <label key={kind}>
          <strong>{kind === 'resume' ? 'Resume' : 'LinkedIn PDF'}</strong>
          <span>{kind === 'resume' ? 'PDF, DOCX, TXT or Markdown' : 'Use LinkedIn’s Save to PDF export'} · up to 5 MB</span>
          <input type="file" aria-label={kind === 'resume' ? 'Resume file' : 'LinkedIn PDF file'}
            accept={kind === 'resume' ? '.pdf,.docx,.txt,.md,.markdown' : '.pdf'}
            onChange={event => {
              const file = event.target.files?.[0];
              event.target.value = '';
              if (file) void importFile(kind, file);
            }} />
        </label>)}
        <form method="dialog"><button className="interview-secondary">Close</button></form>
      </dialog>
    </main>
  </>;
}

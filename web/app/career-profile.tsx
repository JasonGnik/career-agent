'use client';

import { useEffect, useState } from 'react';
import { Badge } from '@astryxdesign/core/Badge';
import { Button } from '@astryxdesign/core/Button';
import type { CandidateProfile, InterviewQuestion, ProfileFact, ProfileValue } from './types';

type Request = <T>(path: string, method?: string, body?: unknown) => Promise<T>;
type Act = (mutation: () => Promise<unknown>, message?: string) => Promise<boolean>;

function display(value: ProfileValue): string {
  if (value === null) return 'Unanswered';
  if (Array.isArray(value)) return value.length ? value.map(display).join(', ') : 'No preference';
  if (typeof value === 'object') return Object.entries(value).map(([k, v]) => `${k.replaceAll('_', ' ')} · ${display(v)}`).join('\n');
  return String(value);
}

function FactRow({ fact, source, sourceUrl, conflict, busy, change }: {
  fact: ProfileFact; source: string; sourceUrl?: string; conflict: boolean; busy: boolean;
  change: (id: string, answer?: string) => Promise<boolean>;
}) {
  const [editing, setEditing] = useState(false);
  const [answer, setAnswer] = useState('');
  const label = fact.key.split('.').slice(1).join(' / ').replaceAll('_', ' ');
  const canEdit = fact.status !== 'superseded' && fact.category !== 'document';
  const badge = { resume: 'Resume', linkedin: 'LinkedIn', interview: 'Interview', user_edit: 'Edit' }[fact.source_kind];
  return <article className="episode">
    <strong>{label}</strong> <Badge label={badge} />
    <p style={{ whiteSpace: 'pre-line' }}>{display(fact.value)}</p>
    {conflict && <small>Conflicting sources · edit to resolve</small>}
    {fact.status === 'declined' && <small>Declined</small>}
    {fact.status === 'active' && fact.confidence < 0.8 && <small>Needs clarification</small>}
    <details><summary>Source and quote</summary>
      <small>{sourceUrl ? <a href={sourceUrl}>{source}</a> : source} · {Math.round(fact.confidence * 100)}% confidence</small>
      <blockquote style={{ whiteSpace: 'pre-wrap' }}>{fact.quote}</blockquote>
    </details>
    {canEdit && !editing && <button type="button" disabled={busy} onClick={() => {
      setAnswer(typeof fact.value === 'string' ? fact.value : fact.quote);
      setEditing(true);
    }}>Edit fact</button>}
    {editing && <form className="settings-form" onSubmit={async event => {
      event.preventDefault();
      if (await change(fact.id, answer)) setEditing(false);
    }}>
      <label>Corrected value<textarea required maxLength={4000} value={answer} onChange={e => setAnswer(e.target.value)} /></label>
      <div className="button-row">
        <Button label={conflict ? 'Save and resolve conflict' : 'Save correction'} type="submit" isDisabled={busy} />
        <button type="button" disabled={busy} onClick={() => setEditing(false)}>Cancel</button>
        <button type="button" disabled={busy} onClick={() => change(fact.id)}>Remove from profile</button>
      </div>
    </form>}
  </article>;
}

function AnswerQuestion({ question, busy, save }: {
  question: InterviewQuestion; busy: boolean; save: (answer: string) => Promise<boolean>;
}) {
  const [answer, setAnswer] = useState('');
  return <form className="settings-form" onSubmit={async e => {
    e.preventDefault();
    if (await save(answer)) setAnswer('');
  }}>
    <label>{question.prompt}<textarea required value={answer} maxLength={4000} onChange={e => setAnswer(e.target.value)} /></label>
    {question.needs_clarification && <p role="status">Your previous answer is saved. Please clarify the value to use.</p>}
    <Button label="Save answer" type="submit" isDisabled={busy || !answer.trim()} />
  </form>;
}

export function CareerProfile({ request, act, busy }: { request: Request; act: Act; busy: boolean }) {
  const [profile, setProfile] = useState<CandidateProfile>();
  const [questions, setQuestions] = useState<InterviewQuestion[]>([]);
  const [selected, setSelected] = useState('');
  const [loadError, setLoadError] = useState('');
  async function read() {
    return Promise.all([request<CandidateProfile>('/profile'), request<InterviewQuestion[]>('/profile/interview/next?limit=100')]);
  }
  useEffect(() => {
    let active = true;
    read().then(([p, q]) => { if (active) { setProfile(p); setQuestions(q); } })
      .catch(e => { if (active) setLoadError(e.message); });
    return () => { active = false; };
  }, [request]);

  function mutate(path: string, method: string, body?: unknown) {
    return act(async () => {
      await request(path, method, body);
      const [p, q] = await read();
      setProfile(p); setQuestions(q); setLoadError('');
    });
  }
  const question = questions.find(q => q.id === selected) || questions[0];
  const facts = profile?.facts || [];
  const sources = new Map(facts.filter(f => f.category === 'document').map(f => [f.source_ref, String(f.value)]));
  const current = facts.filter(f => f.status !== 'superseded' && f.category !== 'document');
  const conflictIds = new Set(Object.values(profile?.conflicts || {}).flat());
  const history = facts.filter(f => f.status === 'superseded');
  const render = (f: ProfileFact) => <FactRow key={f.id} fact={f} busy={busy}
    source={sources.get(f.source_ref) || f.source_ref} conflict={conflictIds.has(f.id)}
    sourceUrl={sources.has(f.source_ref) ? `/api/documents/${f.source_ref}/original` : undefined}
    change={(id, answer) => mutate(`/profile/facts/${id}`, answer === undefined ? 'DELETE' : 'PATCH',
      answer === undefined ? undefined : { answer })} />;

  return <>
    <div className="page-heading"><h1>Career profile</h1></div>
    <section className="panel settings-form">
      <h2>Import your experience</h2>
      {(['resume', 'linkedin'] as const).map(kind => <label key={kind} className="upload-zone">
        <strong>{kind === 'resume' ? 'Upload a resume' : 'Upload your LinkedIn PDF export'}</strong>
        <span>{kind === 'resume' ? 'PDF, DOCX, TXT or Markdown' : 'Use the file from LinkedIn’s Save to PDF'} · up to 5 MB</span>
        <input type="file" disabled={busy} accept={kind === 'resume' ? '.pdf,.docx,.txt,.md,.markdown' : '.pdf'}
          onChange={e => {
            const file = e.target.files?.[0];
            if (!file) return;
            const body = new FormData(); body.append('file', file);
            e.target.value = '';
            void mutate(`/profile/import/${kind}`, 'POST', body);
          }} />
      </label>)}
      {sources.size > 0 && <p>Imported files · {[...sources.values()].join(', ')}</p>}
    </section>
    {loadError && <p className="alert error" role="alert">{loadError}</p>}
    {profile && <><section className="panel settings-form"><h2>Career interview</h2>
      {question ? <>
        <label>Open questions<select value={question.id} onChange={e => setSelected(e.target.value)}>
          {questions.map(q => <option key={q.id} value={q.id}>{q.prompt}</option>)}
        </select></label>
        <AnswerQuestion key={question.id} question={question} busy={busy}
          save={answer => mutate('/profile/interview/answers', 'POST', { question_id: question.id, answer })} />
      </> : <p>No open interview questions.</p>}
    </section>
    <section className="panel settings-form"><h2>Profile facts</h2>
      {!current.length && <p>Upload a document or answer an interview question to add your first facts.</p>}
      {Object.keys(profile.conflicts).length > 0 && <p className="alert warning" role="status">
        {Object.keys(profile.conflicts).length} fields have competing sources. Open a field to review its quotes and save the value to use.
      </p>}
      {[...new Set(current.map(f => f.category))].map(category => <details key={category} open={current.some(f => f.category === category && conflictIds.has(f.id)) || undefined}>
        <summary>{category.replaceAll('_', ' ')} ({current.filter(f => f.category === category).length})</summary>
        {current.filter(f => f.category === category).map(render)}
      </details>)}
      {!!history.length && <details><summary>Superseded facts ({history.length})</summary>{history.map(render)}</details>}
    </section></>}
  </>;
}

import { Button } from '@ui-sdk/react/button';
import { Input } from '@ui-sdk/react/input';
import { Textarea } from '@ui-sdk/react/textarea';
import { useEffect, useState } from 'react';
import { useDictation } from './dictate';
import type { Fact } from './missing-fact';

type Part = Fact & {
  token: string;
  cards: number;
  required_count: number;
  title?: string;
  context?: string;
  links?: string[];
  format?: 'choice' | 'date' | 'number' | 'years' | 'month' | 'year' | 'text';
  confirm?: boolean;
};
export type Question = Part & { job_specific?: boolean; parts?: Part[]; jobs?: string[] };
export type Entry = { token: string; value: string };
export type Impact = { fields: number; cards: number; groups: number; answer: string };

export function impact(fields: number, cards: number) {
  return `${fields} ${fields === 1 ? 'field' : 'fields'} across ${cards} ${cards === 1 ? 'job' : 'jobs'}`;
}

function AnswerInput({ part, value, change, setRecording }: {
  part: Part; value: string; change: (value: string) => void; setRecording: (active: string | undefined) => void;
}) {
  const { recording, mic } = useDictation(value, change);
  useEffect(() => setRecording(recording ? part.token : undefined), [recording, part.token, setRecording]);
  const props = {
    'aria-label': part.label, value, readOnly: recording,
  };
  if (part.options.length > 6) return <select {...props} data-career-choice={part.token} onChange={e => change(e.target.value)}>
    <option value="">Choose an answer…</option>
    {part.options.map(option => <option key={option}>{option}</option>)}
  </select>;
  if (part.options.length) return <div className="reply-pills">
    {part.options.map(option => <Button key={option} type="button" aria-pressed={value === option}
      onClick={() => change(value === option ? '' : option)}>{option}</Button>)}
  </div>;
  if (part.format === 'date') return <Input {...props} onValueChange={change} type="date" />;
  if (part.format === 'month') return <select {...props} data-career-choice={part.token} onChange={e => change(e.target.value)}>
    <option value="">Month</option>
    {Array.from({ length: 12 }, (_, i) => String(i + 1).padStart(2, '0')).map(month =>
      <option key={month}>{month}</option>)}
  </select>;
  if (part.format === 'year') return <Input {...props} onValueChange={change} type="text" inputMode="numeric" pattern="[0-9]{4}" placeholder="YYYY" />;
  if (part.format === 'years' || part.format === 'number') return <Input {...props} onValueChange={change} type="number" min="0"
    step="any" max={part.format === 'years' ? 100 : undefined} placeholder={part.format === 'years' ? 'Years' : 'Number'} />;
  return <>
    {!part.confirm && part.drafts.length > 0 && <div className="fact-drafts">
      {part.drafts.map((draft, index) => <Button type="button" key={draft} disabled={recording}
        onClick={() => change(draft)}><b>Draft {index ? 'B' : 'A'}</b>{draft}</Button>)}
    </div>}
    <div className="reply-compose">
      <Textarea {...props} onValueChange={change} rows={2} maxLength={4000} placeholder="Type your answer…" />
      {part.can_dictate && <div className="reply-send">{mic()}</div>}
    </div>
    {value.length > 4000 && <p role="alert">Please shorten your answer to 4,000 characters.</p>}
  </>;
}

function safeLink(link: string) {
  if (!URL.canParse(link)) return false;
  const url = new URL(link);
  return url.protocol === 'https:' && !url.username && !url.password;
}

function companies(part: Part) {
  return [...part.companies, part.cards === 1 && part.title].filter(Boolean).join(' · ');
}

export function RankedFact({ question, busy, save }: {
  question: Question; busy: boolean; save: (entries: Entry[]) => void;
}) {
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [recording, setRecording] = useState<string>();
  const parts = question.parts ?? [question];
  const entries = parts.map(({ token }) => ({ token, value: answers[token]?.trim() }))
    .filter(entry => entry.value);
  const canSave = !busy && !recording && entries.length > 0 && entries.every(entry => entry.value.length <= 4000);
  const confirm = parts.some(part => part.confirm);
  const shared = parts.every(part => companies(part) === companies(question));
  return <form className="ranked-fact" onSubmit={event => {
    event.preventDefault();
    if (canSave) save(entries);
  }}>
    <h2>{question.label}</h2>
    <p>Required · <strong>{impact(question.required_count, question.cards)}</strong></p>
    {question.jobs ? <>
      <p><strong>{question.companies.join(' · ')}</strong></p>
      <p>Choose an answer only if it applies to every job listed. It won’t be added to your profile.</p>
      <ul>{question.jobs.map((job, index) => <li key={index}>{job}</li>)}</ul>
    </> : shared && (question.companies.length > 3 && !confirm
      ? <details><summary>See companies</summary>{companies(question)}</details> : <p>{companies(question)}</p>)}
    {question.parts && <p>Leave anything you’re unsure of blank. You can return to it later.</p>}
    {parts.map(part => <fieldset className="reply" key={part.token} disabled={busy || (!!recording && recording !== part.token)}
      aria-label={part.label}>
      {question.parts && <legend>{part.label} <small>· {impact(part.required_count, part.cards)}</small></legend>}
      {!shared && <p>{companies(part)}</p>}
      {part.context && part.context !== 'questions' && <p>{part.context}</p>}
      {part.description && <p>{part.description}</p>}
      {part.links?.filter(safeLink).map(link => <p key={link}>
        <a href={link} target="_blank" rel="noreferrer">{link}</a>
      </p>)}
      <AnswerInput part={part} value={answers[part.token] ?? ''} setRecording={setRecording}
        change={value => setAnswers(current => ({ ...current, [part.token]: value }))} />
    </fieldset>)}
    <Button className="primary-button" type="submit" disabled={!canSave} data-agent-confirm={confirm || question.jobs ? "Confirm employer answers" : undefined}>
      {busy ? 'Saving…' : question.jobs ? `Confirm for ${question.cards} jobs`
        : (confirm ? 'Confirm ' : 'Save ') + (entries.length > 1 ? 'answers' : 'answer')}
    </Button>
  </form>;
}

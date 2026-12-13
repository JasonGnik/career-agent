'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';
import { api } from '../api';
import { useDictation } from './dictate';

type Occurrence = { finder_id: number; field_id: string };
export type Fact = Occurrence & {
  version: number; required: boolean; label: string; description?: string; companies: string[]; count: number;
  items?: Fact[];
  suggested_answer?: string; reason?: string; resolution?: string;
  drafts: string[]; options: string[]; can_dictate: boolean; occurrences: Occurrence[];
};
type Proposal = { suggested_answer: string; confirmation_id: string };
type Reply = { answer: string } | Proposal;
const endpoint = '/apply-deck/missing-facts';

export async function loadFacts(finderId?: number) {
  const path = finderId === undefined ? endpoint : endpoint + '?finder_id=' + finderId;
  const result = await api<{ facts: Fact[]; interview?: Fact[] }>(path);
  return result.interview ?? result.facts;
}

type EditorProps = {
  fact: Fact; onSaved: (answer: string) => Promise<void>; disabled: boolean; onBusy?: (busy: boolean) => void;
};

export function MissingFact(props: EditorProps) {
  return props.fact.items
    ? <InterviewChoices {...props} items={props.fact.items} />
    : <SingleFact {...props} />;
}

function choiceKey(item: Fact) {
  return [item.finder_id, item.version, item.field_id].join('/');
}

function InterviewChoices({ fact, items, onSaved, disabled, onBusy }: EditorProps & { items: Fact[] }) {
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const selected = items.filter(item => answers[choiceKey(item)]);

  async function save() {
    const body = JSON.stringify({ answers: selected.map(item => ({
      finder_id: item.finder_id, field_id: item.field_id, version: item.version, choice: answers[choiceKey(item)],
    })) });
    onBusy?.(true);
    setSaving(true);
    setError('');
    try {
      await api(endpoint + '/choices', { method: 'POST', body });
      await onSaved(selected.map(item => item.label + ' ' + answers[choiceKey(item)]).join(' '));
      setAnswers({});
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save your choices.');
    } finally {
      setSaving(false);
      onBusy?.(false);
    }
  }

  return <fieldset className="fact-editor" disabled={disabled || saving}>
    <legend>{fact.required && 'Required · '}{fact.label}</legend>
    <p>Choose what you know. Unanswered items stay open.</p>
    {items.map(item => {
      const key = choiceKey(item);
      return <div className="interview-choice" key={key} role="group" aria-label={item.label}>
        <div><small>{item.companies.join(' · ')}</small>{item.label}</div>
        <div className="reply-pills">
          {item.options.map(option => <button type="button" key={option} aria-pressed={answers[key] === option}
            onClick={() => setAnswers(current => ({ ...current, [key]: current[key] === option ? '' : option }))}>
            {option}
          </button>)}
        </div>
      </div>;
    })}
    <button className="primary-button" type="button" onClick={save} disabled={!selected.length}>
      {saving ? 'Saving…' : 'Save choices'}
    </button>
    {error && <p role="alert">{error}</p>}
  </fieldset>;
}

function SingleFact({ fact, onSaved, disabled, onBusy }: EditorProps) {
  const [thoughts, setThoughts] = useState('');
  const [proposal, setProposal] = useState<Proposal>();
  const [writing, setWriting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const { recording, mic } = useDictation(thoughts, setThoughts);
  const { finder_id, field_id, version, suggested_answer } = fact;

  async function save(input: { choice: string } | { raw_thoughts: string; save_original?: boolean } | { confirmation_id: string }) {
    onBusy?.(true);
    setSaving(true);
    setError('');
    try {
      const body = JSON.stringify({ finder_id, field_id, version, ...input });
      const result = await api<Reply>(endpoint, { method: 'POST', body });
      if ('confirmation_id' in result) setProposal(result);
      else await onSaved(result.answer);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save your answer.');
    } finally {
      setSaving(false);
      onBusy?.(false);
    }
  }

  return <fieldset className="fact-editor" disabled={disabled || saving}>
    <legend>{fact.required && 'Required · '}{fact.label}</legend>
    {fact.description && <details><summary>Question details</summary>{fact.description}</details>}
    {proposal ? <div>
      <p>Review the wording before saving it to your profile.</p>
      <blockquote>{proposal.suggested_answer}</blockquote>
      <div className="fact-options">
        <button type="button" onClick={() => save({ confirmation_id: proposal.confirmation_id })}>Confirm and save</button>
        <button type="button" onClick={() => setProposal(undefined)}>Change notes</button>
        <button type="button" onClick={() => save({ raw_thoughts: thoughts.trim(), save_original: true })}>Save original notes</button>
      </div>
    </div> : <>
      {fact.reason && <p>{fact.reason}</p>}
      {suggested_answer && !writing && <div className="fact-drafts">
        <button type="button" disabled={recording} onClick={() => save({ choice: suggested_answer })}>
          <b>Confirm</b>{suggested_answer}
        </button>
      </div>}
      {fact.drafts.length > 0 && <div className="fact-drafts">
        {fact.drafts.map((text, index) => <button type="button" key={text} disabled={recording}
          onClick={() => save({ choice: text })}><b>Draft {index ? 'B' : 'A'}</b>{text}</button>)}
      </div>}
      {fact.options.length > 0 && <div className="fact-options">
        {fact.options.map(option => <button type="button" key={option} disabled={recording}
          onClick={() => save({ choice: option })}>{option}</button>)}
      </div>}
      {fact.can_dictate && <>
        <div className="fact-actions">
          {mic('Dictate raw thoughts', () => setWriting(true))}
          {!writing && <button type="button" className="fact-type" onClick={() => setWriting(true)}>Type instead</button>}
          <span>→ One short paragraph</span>
        </div>
        {writing && <div className="fact-compose">
          <textarea aria-label="Raw thoughts" placeholder="What happened? A few details are enough." rows={2}
            maxLength={4000} value={thoughts} readOnly={recording} onChange={e => setThoughts(e.target.value)} />
          <button type="button" disabled={recording || !thoughts.trim() || thoughts.length > 4000}
            onClick={() => save({ raw_thoughts: thoughts.trim() })}>Draft &amp; save</button>
          <button type="button" disabled={recording || !thoughts.trim() || thoughts.length > 4000}
            onClick={() => save({ raw_thoughts: thoughts.trim(), save_original: true })}>Save original notes</button>
        </div>}
      </>}
    </>}
    {thoughts.length > 4000 && <p role="alert">Please shorten your thoughts to 4,000 characters.</p>}
    {saving && <p role="status">Saving your answer…</p>}
    {error && <p role="alert">{error}</p>}
  </fieldset>;
}

export function CardFacts({ finderId, version, refresh, disabled, openAnswers, onBusy }: {
  finderId: number; version: number; refresh: () => Promise<void>; disabled: boolean;
  openAnswers: () => void; onBusy?: (busy: boolean) => void;
}) {
  const [facts, setFacts] = useState<Fact[]>();
  const [saved, setSaved] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    setFacts(undefined);
    setError('');
    loadFacts(finderId)
      .then(result => { if (active) setFacts(result); })
      .catch(reason => { if (active) setError(reason.message); });
    return () => { active = false; };
  }, [finderId, version]);
  const current = facts?.[0];
  return <div className="card-facts">
    {saved && <p role="status">Saved to your profile. {saved}</p>}
    {error ? <p role="alert">{error}</p> : !facts ? <p role="status">Checking your profile…</p>
      : current ? <MissingFact key={current.finder_id + '/' + current.field_id} fact={current}
        disabled={disabled} onBusy={onBusy} onSaved={async answer => {
          setSaved(answer);
          setFacts(facts.slice(1));
          await refresh();
        }} /> : <p>Check Answers for files and questions specific to this application.</p>}
    <div className="fact-links">
      <button type="button" disabled={disabled} onClick={openAnswers}>Review answers</button>
      <Link href="/interview#missing">Answer across jobs in Interview →</Link>
    </div>
  </div>;
}

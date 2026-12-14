'use client';

import { Button } from '@ui-sdk/react/button';
import { Textarea } from '@ui-sdk/react/textarea';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import { api } from '../api';
import { useDictation } from './dictate';

type Occurrence = { finder_id: number; field_id: string };
export type Fact = Occurrence & {
  version: number; required: boolean; label: string; description?: string; companies: string[]; count: number;
  drafts: string[]; options: string[]; can_dictate: boolean; occurrences: Occurrence[];
};
const endpoint = '/apply-deck/missing-facts';

export async function loadFacts(finderId?: number) {
  const path = finderId === undefined ? endpoint : endpoint + '?finder_id=' + finderId;
  return (await api<{ facts: Fact[] }>(path)).facts;
}

export function MissingFact({ fact, onSaved, disabled, onBusy }: {
  fact: Fact; onSaved: (answer: string) => Promise<void>; disabled: boolean; onBusy?: (busy: boolean) => void;
}) {
  const [thoughts, setThoughts] = useState('');
  const [writing, setWriting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const { recording, mic } = useDictation(thoughts, setThoughts);
  const { finder_id, field_id, version } = fact;

  async function save(input: { choice: string } | { raw_thoughts: string }) {
    onBusy?.(true);
    setSaving(true);
    setError('');
    try {
      const body = JSON.stringify({ finder_id, field_id, version, ...input });
      const result = await api<{ answer: string }>(endpoint, { method: 'POST', body });
      await onSaved(result.answer);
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
    {fact.drafts.length > 0 && <div className="fact-drafts">
      {fact.drafts.map((text, index) => <Button type="button" key={text} disabled={recording}
        onClick={() => save({ choice: text })}><b>Draft {index ? 'B' : 'A'}</b>{text}</Button>)}
    </div>}
    {fact.options.length > 0 && <div className="fact-options">
      {fact.options.map(option => <Button type="button" key={option} disabled={recording}
        onClick={() => save({ choice: option })}>{option}</Button>)}
    </div>}
    {fact.can_dictate && <>
      <div className="fact-actions">
        {mic('Dictate raw thoughts', () => setWriting(true))}
        {!writing && <Button type="button" className="fact-type" onClick={() => setWriting(true)}>Type instead</Button>}
        <span>→ One short paragraph</span>
      </div>
      {writing && <div className="fact-compose">
        <Textarea aria-label="Raw thoughts" placeholder="What happened? A few details are enough." rows={2}
          maxLength={4000} value={thoughts} readOnly={recording} onValueChange={setThoughts} />
        <Button type="button" disabled={recording || !thoughts.trim() || thoughts.length > 4000}
          onClick={() => save({ raw_thoughts: thoughts.trim() })}>Draft &amp; save</Button>
      </div>}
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
      <Button type="button" disabled={disabled} onClick={openAnswers}>Review answers</Button>
      <Link href="/interview#missing">Answer across jobs in Interview →</Link>
    </div>
  </div>;
}

'use client';

import { Button } from '@ui-sdk/react/button';
import { Textarea } from '@ui-sdk/react/textarea';
import { useState } from 'react';
import { QuestionInstructions } from '../apply/question-instructions';
import { api } from '../api';

type Occurrence = { finder_id: number; field_id: string };
export type Fact = Occurrence & {
  version: number; required: boolean; label: string; description?: string; companies: string[]; count: number;
  drafts: string[]; options: string[]; can_draft: boolean; can_polish?: boolean; occurrences: Occurrence[];
};
const endpoint = '/apply-deck/missing-facts';

export function DraftButton({finderId, fieldId, version, notes, onBusy, onChange}: {
  finderId: number; fieldId: string; version: number; notes: string;
  onBusy?: (busy: boolean) => void; onChange: (text: string) => void;
}) {
  const [drafting, setDrafting] = useState(false);
  const [original, setOriginal] = useState('');
  const [error, setError] = useState('');
  if (!notes.trim()) return null;
  if (notes.length > 4000) return <small>Shorten your notes to 4,000 characters to draft with AI.</small>;

  async function draft() {
    setError('');
    setDrafting(true);
    onBusy?.(true);
    try {
      const body = JSON.stringify({field_id: fieldId, version, notes: notes.trim()});
      const result = await api<{answer: string}>(`/apply-deck/${finderId}/draft-answer`, {method: 'POST', body});
      setOriginal(notes);
      onChange(result.answer);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not draft this answer.');
    } finally {
      setDrafting(false);
      onBusy?.(false);
    }
  }

  return <>
    <Button type="button" disabled={drafting} onClick={draft}>{drafting ? 'Drafting…' : 'Draft with AI'}</Button>
    {original && <Button type="button" onClick={() => {
      onChange(original); setOriginal(''); setError('');
    }}>Restore notes</Button>}
    {error && <small role="alert">{error}</small>}
  </>;
}

export function MissingFact({ fact, onSaved, disabled, onBusy }: {
  fact: Fact; onSaved: (answer: string) => Promise<void>; disabled: boolean; onBusy?: (busy: boolean) => void;
}) {
  const [thoughts, setThoughts] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const { finder_id, field_id, version } = fact;

  async function save(input: { choice: string } | { raw_thoughts: string } | { edited_answer: string }) {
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
    {fact.description && <QuestionInstructions description={fact.description}/>}
    {fact.drafts.length > 0 && <div className="fact-drafts">
      {fact.drafts.map(text => <Button type="button" key={text}
        onClick={() => save({ choice: text })}>{text}</Button>)}
    </div>}
    {fact.options.length > 0 && <div className="fact-options">
      {fact.options.map(option => <Button type="button" key={option}
        onClick={() => save({ choice: option })}>{option}</Button>)}
    </div>}
    {!fact.options.length && <div className="fact-compose">
      <Textarea aria-label="Your answer" placeholder={fact.can_draft ? 'Write a few details in your own words.' : 'Paste your LinkedIn profile URL.'} rows={2}
        maxLength={4000} value={thoughts} onValueChange={setThoughts} />
      {fact.can_polish && <DraftButton finderId={finder_id} fieldId={field_id} version={version}
        notes={thoughts} onBusy={onBusy} onChange={setThoughts}/>}
      <Button type="button" disabled={!thoughts.trim() || thoughts.length > 4000}
        onClick={() => save(fact.can_polish ? {edited_answer: thoughts.trim()} : {raw_thoughts: thoughts.trim()})}>Save</Button>
    </div>}
    {thoughts.length > 4000 && <p role="alert">Please shorten your thoughts to 4,000 characters.</p>}
    {saving && <p role="status">Saving your answer…</p>}
    {error && <p role="alert">{error}</p>}
  </fieldset>;
}

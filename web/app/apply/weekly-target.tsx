import {useRef, useState, type FormEvent} from 'react';
import {api, ApiError} from '../api';
import type {Deck} from './state';
import {searchPath} from '../finder/search-path';

export function WeeklyTarget({weekly, onSaved, onConflict, searchId, showProgress = true}: {
  weekly: NonNullable<Deck['weekly']>;
  onSaved: (target: {limit: number; revision: number}) => void;
  onConflict: () => Promise<void>;
  searchId?: string;
  showProgress?: boolean;
}) {
  const [draft, setDraft] = useState<{value: string; revision: number} | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const edit = useRef<HTMLButtonElement>(null);

  function close(message = '') {
    setDraft(null);
    setError(message);
    requestAnimationFrame(() => edit.current?.focus());
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (saving || draft === null) return;
    const limit = Number(draft.value);
    if (!/^\d+$/.test(draft.value) || !Number.isSafeInteger(limit) || limit < 1) {
      setError('Enter a positive whole number.');
      return;
    }
    setSaving(true);
    setError('');
    try {
      const saved = await api<{limit: number; revision: number}>(searchPath('/apply-deck/weekly-target', searchId), {
        method: 'PUT', body: JSON.stringify({limit, revision: draft.revision}),
      });
      onSaved(saved);
      close();
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        await onConflict();
        close('The weekly target changed in another tab. Reopen the editor to try again.');
        return;
      }
      setError('Could not save the weekly target. Try again.');
    } finally {
      setSaving(false);
    }
  }

  return <div className="weekly-target" onKeyDown={event => {
    event.stopPropagation();
    if (event.key === 'Escape' && !saving) close();
  }}>
    {showProgress && <strong aria-live="polite">{weekly.found} found · {weekly.picked} of {weekly.limit} picked this week</strong>}
    {weekly.daily_limit && (showProgress || draft) && <span>{weekly.daily_limit} per day{draft && ' · Saving a weekly target removes the daily limit.'}</span>}
    {draft === null
      ? <button ref={edit} onClick={() => {
          setDraft({value: String(weekly.limit), revision: weekly.revision ?? 0});
          setError('');
        }}>Edit weekly target</button>
      : <form onSubmit={save} noValidate>
        <label>Weekly target <input type="number" inputMode="numeric" min="1" step="1" required
          autoFocus disabled={saving} value={draft.value} onChange={event => {
            setDraft({...draft, value: event.target.value});
            setError('');
          }}/></label>
        <button type="submit" disabled={saving}>{saving ? 'Saving…' : 'Save'}</button>
        <button type="button" disabled={saving} onClick={() => close()}>Cancel</button>
      </form>}
    {error && <p role="alert">{error}</p>}
  </div>;
}

import {useRef, useState, type FormEvent} from 'react';
import {api} from '../api';
import type {Deck} from './state';

export function WeeklyTarget({weekly, onSaved}: {
  weekly: NonNullable<Deck['weekly']>; onSaved: (limit: number) => void
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const edit = useRef<HTMLButtonElement>(null);

  function close() {
    setDraft(null);
    setError('');
    requestAnimationFrame(() => edit.current?.focus());
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (saving || draft === null) return;
    const limit = Number(draft);
    if (!/^\d+$/.test(draft) || !Number.isSafeInteger(limit) || limit < 1) {
      setError('Enter a positive whole number.');
      return;
    }
    setSaving(true);
    setError('');
    try {
      const saved = await api<{limit: number}>('/apply-deck/weekly-target', {
        method: 'PUT', body: JSON.stringify({limit}),
      });
      onSaved(saved.limit);
      close();
    } catch {
      setError('Could not save the weekly target. Try again.');
    } finally {
      setSaving(false);
    }
  }

  return <div className="weekly-target" onKeyDown={event => {
    event.stopPropagation();
    if (event.key === 'Escape' && !saving) close();
  }}>
    <strong aria-live="polite">{weekly.found} found · {weekly.picked} of {weekly.limit} picked this week</strong>
    {draft === null
      ? <button ref={edit} onClick={() => setDraft(String(weekly.limit))}>Edit weekly target</button>
      : <form onSubmit={save} noValidate>
        <label>Weekly target <input type="number" inputMode="numeric" min="1" step="1" required
          autoFocus disabled={saving} value={draft} onChange={event => {
            setDraft(event.target.value);
            setError('');
          }}/></label>
        <button type="submit" disabled={saving}>{saving ? 'Saving…' : 'Save'}</button>
        <button type="button" disabled={saving} onClick={close}>Cancel</button>
        {error && <p role="alert">{error}</p>}
      </form>}
  </div>;
}

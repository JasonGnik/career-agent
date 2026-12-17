import { useEffect, useState, type FormEvent } from 'react';
import { api, ApiError } from '../api';
import type { Deck } from '../apply/state';
import type { Intake } from './intake-fields';

type Weekly = NonNullable<Deck['weekly']>;

export function WeeklyTarget({ data, update }: { data: Intake; update: (data: Intake) => void }) {
  const [weekly, setWeekly] = useState<Weekly>();
  const [value, setValue] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);
  const draft = data.edited?.some(id => id === 'picks' || id === 'period');

  async function load(signal?: AbortSignal) {
    try {
      const { weekly } = await api<Deck>('/apply-deck', { signal });
      if (!weekly) throw new Error('Missing weekly target.');
      setWeekly(weekly);
      setValue(String(weekly.limit));
    } catch {
      if (!signal?.aborted) setError('Could not load your target. Reload to try again.');
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, []);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!weekly || saving) return;
    const limit = Number(value);
    if (!/^\d+$/.test(value) || !Number.isSafeInteger(limit) || limit < 1) {
      setError('Enter a positive whole number.');
      return;
    }
    setSaving(true);
    setError('');
    try {
      await api('/apply-deck/weekly-target', {
        method: 'PUT', body: JSON.stringify({ limit, revision: weekly.revision }),
      });
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) {
        await load();
        setError('Your target changed in another tab. Check the new target before saving.');
      } else setError('Could not save your target. Try again.');
      setSaving(false);
      return;
    }
    try {
      await load();
      update(await api<Intake>('/profile/intake', draft ? {
        method: 'POST', body: JSON.stringify({ edits: { picks: null, period: null } }),
      } : {}));
      setSaved(true);
    } catch {
      setError('Target saved. Reload to check your profile before confirming.');
    } finally {
      setSaving(false);
    }
  }

  return <div className="profile-target">
    {weekly && <>
      <form onSubmit={save} noValidate>
        <label><input type="number" inputMode="numeric" min="1" step="1" required disabled={saving}
          aria-label="Weekly target" value={value} onChange={event => {
            setValue(event.target.value);
            setSaved(false);
            setError('');
          }} /> jobs per week</label>
        <button type="submit" disabled={saving}>{saving ? 'Saving…' : 'Save target'}</button>
        {saved && <small role="status">Target saved.</small>}
      </form>
      <small>{weekly.found} found · {weekly.picked} of {weekly.limit} picked this week</small>
      {weekly.daily_limit && <small>{weekly.daily_limit} per day. Saving a weekly target removes the daily review limit.</small>}
      {draft && <small>Saving replaces the review pace in your interview draft.</small>}
      {(data.missing.includes('picks') || data.missing.includes('period')) &&
        <small>Save a target to finish this part of your profile.</small>}
    </>}
    {error && <p role="alert">{error}</p>}
    <a href="#automation">Daily apply cap and automation →</a>
  </div>;
}

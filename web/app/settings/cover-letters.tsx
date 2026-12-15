import { useEffect, useState, type FormEvent } from 'react';
import { api } from '../api';

type Preference = { cover_letters: boolean; cover_letter_voice: string };
const path = '/apply-deck/cover-letters';

export function CoverLetters() {
  const [saved, setSaved] = useState<Preference>();
  const [choice, setChoice] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    api<Preference>(path, { signal: controller.signal }).then(value => {
      setSaved(value);
      setChoice(value.cover_letters ? value.cover_letter_voice : 'off');
    }).catch(() => {
      if (!controller.signal.aborted) setError('Could not load your cover letter preference.');
    });
    return () => controller.abort();
  }, []);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!saved) return;
    setBusy(true);
    setError('');
    const preference = { cover_letters: choice !== 'off', cover_letter_voice: choice === 'off' ? saved.cover_letter_voice : choice };
    try {
      setSaved(await api<Preference>(path, { method: 'PUT', body: JSON.stringify(preference) }));
      setDone(true);
    } catch {
      setError('Could not save your cover letter preference. Try again.');
    } finally {
      setBusy(false);
    }
  }

  return <form className="settings-panel" onSubmit={save}>
    <h2>Cover letters</h2>
    {saved && <>
      <label>For new applications
        <select disabled={busy} value={choice} onChange={event => { setChoice(event.target.value); setDone(false); }}>
          <option value="off">Skip cover letters</option>
          <option value="direct">Direct</option>
          <option value="warm">Warm</option>
          <option value="formal">Formal</option>
        </select>
      </label>
      <p>{choice === 'off' ? 'If a letter is required, you can add one during review.' :
        'Apply uses this voice for the default letter. Your own template takes priority.'}</p>
      <div className="settings-actions">
        <button type="submit" disabled={busy || choice === (saved.cover_letters ? saved.cover_letter_voice : 'off')}>Save cover letters</button>
        {done && <strong role="status">Saved</strong>}
      </div>
    </>}
    {error && <p role="alert">{error}</p>}
  </form>;
}

import { useEffect, useState } from 'react';
import { api } from '../api';

type Letter = { cover_letters: boolean; cover_letter_voice: string };

export function LetterSettings() {
  const [letter, setLetter] = useState<Letter>();
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    api<Letter>('/profile/letter', { signal: controller.signal }).then(setLetter).catch(reason => {
      if (!controller.signal.aborted) setError(reason.message);
    });
    return () => controller.abort();
  }, []);

  async function save() {
    setSaving(true);
    setError('');
    try {
      setLetter(await api<Letter>('/profile/letter', { method: 'POST', body: JSON.stringify(letter) }));
      setSaved(true);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save cover letter preferences.');
    } finally {
      setSaving(false);
    }
  }

  return <form id="letters" className="settings-panel" onChange={() => setSaved(false)} onSubmit={event => {
    event.preventDefault();
    void save();
  }}>
    <h2>Cover letter</h2>
    {error && <p role="alert">{error}</p>}
    {letter && <fieldset className="settings-fields" disabled={saving}>
      <label>
        <input type="checkbox" checked={letter.cover_letters}
          onChange={event => setLetter({ ...letter, cover_letters: event.target.checked })} />
        Include a cover letter
      </label>
      <label>Writing style
        <textarea rows={3} maxLength={4000} value={letter.cover_letter_voice} onChange={event => setLetter({ ...letter, cover_letter_voice: event.target.value })}
          placeholder="Direct and professional" required />
      </label>
      <p>Applies to new applications.</p>
      <div className="settings-actions">
        <button type="submit" disabled={!letter.cover_letter_voice.trim()}>{saving ? 'Saving…' : 'Save cover letter settings'}</button>
      </div>
      {saved && <p role="status">Cover letter settings saved.</p>}
    </fieldset>}
  </form>;
}

import { useState } from 'react';
import { api } from '../api';
import { LetterImport } from '../letter-import';

export function CoverTemplate({ template, onSaved }: { template: string; onSaved: (template: string) => void }) {
  const [value, edit] = useState(template);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);

  function accept(text: string) {
    onSaved(text);
    edit(text);
    setError('');
    setSaved(true);
  }

  return <details className="cover-template">
    <summary>Cover letter template</summary>
    <form onSubmit={async event => {
      event.preventDefault();
      setBusy(true);
      setError('');
      try {
        const result = await api<{ value: string }>('/apply-deck/intake', {
          method: 'POST', body: JSON.stringify({ id: 'template', value }),
        });
        accept(result.value);
      } catch (reason) {
        setError(reason instanceof Error ? reason.message : 'Could not save template.');
      } finally {
        setBusy(false);
      }
    }}>
      <small>Use {'{role}, {company}, {why_team} and {name}'} to insert details.</small>
      <textarea aria-label="Cover letter template" rows={9} value={value} maxLength={12000} disabled={busy}
        onChange={event => { edit(event.target.value); setSaved(false); }} />
      <button type="submit" disabled={busy || value === template}>Save template</button>
      {saved && <small role="status">Template saved.</small>}
      {error && <p role="alert">{error}</p>}
    </form>
    <LetterImport onSaved={accept} />
  </details>;
}

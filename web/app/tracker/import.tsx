import { useRef, useState } from 'react';
import { api } from '../api';

export function AddApplication({ added }: { added: (count: number) => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [csv, setCsv] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  async function save(form: HTMLFormElement) {
    const data = new FormData(form);
    const file = data.get('file');
    const fields = ['company', 'role', 'date'];
    setSaving(true);
    setError('');
    try {
      if (file instanceof File && file.size > 500_000) throw new Error('Choose a CSV file under 500 KB.');
      const csv_text = file instanceof File ? await file.text()
        : fields.join(',') + '\n' + fields.map(key => '"' + String(data.get(key)).replaceAll('"', '""') + '"').join(',');
      if (!csv_text.trim()) throw new Error('Choose a CSV file with at least one application.');
      const result = await api<{added: number}>('/applications/import', {
        method: 'POST', body: JSON.stringify({csv_text}),
      });
      added(result.added);
      form.reset();
      dialog.current?.close();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Couldn’t save your applications. Try again.');
    } finally {
      setSaving(false);
    }
  }

  return <>
    <button className="primary-button" aria-haspopup="dialog" onClick={() => dialog.current?.showModal()}>Add application</button>
    <dialog className="tracker-import" ref={dialog} aria-labelledby="import-title"
      onCancel={e => { if (saving) e.preventDefault(); }} onClose={() => setError('')}>
      <form onSubmit={e => { e.preventDefault(); void save(e.currentTarget); }}>
        <h2 id="import-title">{csv ? 'Import applications' : 'Add application'}</h2>
        <p>Record jobs you applied to elsewhere. Nothing will be sent.</p>
        {csv ? <>
          <label>CSV file<input name="file" type="file" accept=".csv,text/csv" required /></label>
          <p>Start with the header <code>company,role,date</code>. Use YYYY-MM-DD for dates. Duplicate entries are skipped.</p>
        </> : <>
          <label>Company<input name="company" maxLength={200} required /></label>
          <label>Role<input name="role" maxLength={200} required /></label>
          <label>Date applied<input name="date" type="date" min="1900-01-01" required /></label>
        </>}
        {error && <p role="alert">{error}</p>}
        <footer>
          <button type="button" disabled={saving} onClick={() => {setCsv(!csv); setError('');}}>
            {csv ? 'Enter manually' : 'Import CSV'}
          </button>
          <button type="button" disabled={saving} onClick={() => dialog.current?.close()}>Cancel</button>
          <button className="primary-button" disabled={saving}>{saving ? 'Saving…' : csv ? 'Import' : 'Save'}</button>
        </footer>
      </form>
    </dialog>
  </>;
}

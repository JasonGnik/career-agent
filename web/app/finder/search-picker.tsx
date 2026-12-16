import { useEffect, useState, type FormEvent } from 'react';
import { api } from '../api';

type Search = {id: string; name: string};

export function SearchPicker({searchId, onSelect, manage = false}: {
  searchId: string; onSelect: (id: string, created?: boolean) => void; manage?: boolean;
}) {
  const [searches, setSearches] = useState<Search[]>([]);
  const [editor, setEditor] = useState<'create' | 'rename' | null>(null);
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const selected = searches.find(search => search.id === searchId);

  useEffect(() => {
    const controller = new AbortController();
    api<Search[]>('/finder/searches', {signal: controller.signal}).then(setSearches).catch(err => {
      if (!controller.signal.aborted) setError(err.message);
    });
    return () => controller.abort();
  }, []);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (busy || !name.trim()) return;
    setBusy(true);
    setError('');
    try {
      const rename = editor === 'rename';
      const result = await api<Search>(rename ? '/finder/searches/' + encodeURIComponent(searchId) : '/finder/searches', {
        method: rename ? 'PATCH' : 'POST', body: JSON.stringify({name: name.trim()}),
      });
      setSearches(current => rename ? current.map(search => search.id === result.id ? result : search) : [...current, result]);
      setEditor(null);
      if (!rename) onSelect(result.id, true);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save the search.');
    } finally {
      setBusy(false);
    }
  }

  if (!manage && searches.length < 2) return null;
  return <div className="finder-searches">
    {searches.length > 0 && <label>Search run
      <select value={searchId} disabled={busy || editor !== null} onChange={e => onSelect(e.target.value)}>
        {!selected && <option value={searchId}>Search unavailable</option>}
        {searches.map(search => <option key={search.id} value={search.id}>{search.name}</option>)}
      </select>
    </label>}
    {manage && (editor ? <form onSubmit={save}>
      <label>Search name <input value={name} onChange={e => setName(e.target.value)} maxLength={60} required autoFocus disabled={busy}/></label>
      <button disabled={busy || !name.trim()}>{editor === 'create' ? 'Create search' : 'Save name'}</button>
      <button type="button" disabled={busy} onClick={() => {setEditor(null); setError('');}}>Cancel</button>
    </form> : searches.length > 0 && <>
      <button onClick={() => {setName(''); setEditor('create');}}>New search</button>
      {selected && <button onClick={() => {setName(selected.name); setEditor('rename');}}>Rename search</button>}
    </>)}
    {error && <p role="alert">{error}</p>}
  </div>;
}

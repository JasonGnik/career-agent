import { useState } from 'react';
import { api } from '../api';
import { searchPath } from './search-path';

export function JobLink({searchId}: {searchId?: string}) {
  const [url, setUrl] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function add() {
    if (busy || !url.trim()) return;
    setBusy(true);
    setError('');
    try {
      const {id} = await api<{id: number}>(searchPath('/finder/jobs', searchId),
        {method: 'POST', body: JSON.stringify({url})});
      window.location.assign(searchPath('/finder?view=results&job=' + id, searchId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not add the job.');
      setBusy(false);
    }
  }
  return <div className="job-link">
    <div>
      <input type="url" aria-label="Job link" placeholder="Paste a job link" maxLength={2048} value={url}
        disabled={busy} onChange={e => {setUrl(e.target.value); setError('');}}
        onKeyDown={e => {if (e.key === 'Enter') void add();}} />
      <button type="button" onClick={add} disabled={busy || !url.trim()}>{busy ? 'Checking…' : 'Add job'}</button>
    </div>
    {error ? <small role="alert">{error}</small> : <small>Greenhouse, Lever or Ashby</small>}
  </div>;
}

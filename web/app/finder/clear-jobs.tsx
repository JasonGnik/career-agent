import { useRef, useState } from 'react';
import { api } from '../api';
import { searchPath } from './search-path';

export function ClearJobs({searchId, count, label, disabled, onCleared}: {
  searchId: string; count?: number; label: string; disabled: boolean; onCleared: (cleared: number) => Promise<void>;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [snapshot, setSnapshot] = useState<number>();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  if (!count) return null;
  const total = snapshot ?? count;

  async function clear() {
    setPending(true);
    setError('');
    try {
      const path = searchPath(`/finder/backlog?confirmed_count=${total}`, searchId);
      const {cleared} = await api<{cleared: number}>(path, {method: 'DELETE'});
      dialog.current?.close();
      await onCleared(cleared);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not clear jobs.');
    } finally {
      setPending(false);
    }
  }

  return <>
    <button className="clear-jobs" disabled={disabled} onClick={() => {
      setSnapshot(count);
      setError('');
      dialog.current?.showModal();
    }}>{label}</button>
    <dialog className="clear-jobs-dialog" ref={dialog} aria-labelledby="clear-title" aria-describedby="clear-detail"
      onClose={() => setSnapshot(undefined)} onCancel={event => {if (pending) event.preventDefault();}}>
      <h2 id="clear-title">Clear {total.toLocaleString('en-US')} found {total === 1 ? 'job' : 'jobs'}?</h2>
      <div id="clear-detail">
        <p>This stops preparation and removes jobs from this search, including review drafts and dry runs. These jobs can appear in future searches.</p>
        <p>You keep your profile, interview answers, submitted applications and application history. You can’t undo this.</p>
      </div>
      {error && <p role="alert">{error}</p>}
      <div className="plan-actions">
        <button disabled={pending} onClick={() => dialog.current?.close()}>Cancel</button>
        <button disabled={pending || disabled} onClick={clear}>{pending ? 'Clearing…' : label}</button>
      </div>
    </dialog>
  </>;
}

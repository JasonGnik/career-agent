import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { api } from '../api';
import { searchPath } from './search-path';

export function ClearJobs({searchId, count, label, disabled, onCleared}: {
  searchId: string; count?: number; label: string; disabled: boolean; onCleared: (cleared: number) => Promise<void>;
}) {
  const [snapshot, setSnapshot] = useState<number>();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  useEffect(() => {
    if (disabled || count !== snapshot) {
      clearTimeout(timer.current);
      setSnapshot(undefined);
    }
  }, [count, disabled, snapshot]);

  async function clear(total: number) {
    clearTimeout(timer.current);
    setPending(true);
    try {
      const path = searchPath('/finder/backlog?confirmed_count=' + total, searchId);
      const {cleared} = await api<{cleared: number}>(path, {method: 'DELETE'});
      await onCleared(cleared);
    } catch {
      setError('Couldn’t clear this search. Refresh and check the job count.');
    } finally {
      setPending(false);
      setSnapshot(undefined);
    }
  }

  if (!count) return null;
  return <>
    <button className="clear-jobs" disabled={disabled || !!snapshot} onClick={event => {
      event.currentTarget.closest<HTMLElement>(':popover-open')?.hidePopover();
      setSnapshot(count);
      setError('');
      timer.current = setTimeout(() => void clear(count), 10000);
    }}>{label}</button>
    {(snapshot || error) && createPortal(<div className="undo-toast" role="status">
      {error || (pending ? 'Clearing jobs…' : <>Clearing {snapshot} found jobs in 10 seconds. Application history stays.</>)}
      {error ? <button onClick={() => setError('')}>Dismiss</button> : !pending && <>
        <button onClick={() => {clearTimeout(timer.current); setSnapshot(undefined);}}>Undo</button>
        <button onClick={() => void clear(count)}>Clear now</button>
      </>}
    </div>, document.body)}
  </>;
}

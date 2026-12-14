import { Button } from '@ui-sdk/react/button';
import { useRef, useState } from 'react';
import { api } from '../api';
import { impact, RankedFact, type Entry, type Impact, type Question } from './ranked-fact';

export function RepeatedConfirmations({ disabled, queue, onSaved }: {
  disabled: boolean; queue: Question[]; onSaved: (item: Question) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [index, setIndex] = useState(0);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState('');
  const current = queue[index];

  function advance(position: number, message = '') {
    setError('');
    setResult(message);
    setIndex(position);
    dialog.current?.scrollTo(0, 0);
  }

  async function save([entry]: Entry[]) {
    setBusy(true);
    setResult('');
    setError('');
    try {
      const saved = await api<Impact>('/apply-deck/repeated-confirmations', {
        method: 'POST', body: JSON.stringify(entry),
      });
      advance(index, `${saved.answer} · Filled ${impact(saved.fields, saved.cards)}.`);
      onSaved(current);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not confirm these answers.');
    } finally {
      setBusy(false);
    }
  }

  return <>
    {queue.length > 0 && <Button type="button" className="interview-link review-confirmations" disabled={disabled}
      onClick={() => { setOpen(true); dialog.current?.showModal(); }}>Review repeated confirmations</Button>}
    <dialog className="repeated interview-transcript" ref={dialog} aria-label="Repeated confirmations"
      onCancel={event => { if (busy) event.preventDefault(); }} onClose={() => { setOpen(false); advance(0); }}>
      <div className="interview-speaker">Repeated confirmations · {queue.length - index} left</div>
      {result && <p role="status">{result}</p>}
      {error && <p role="alert">{error}</p>}
      {open && current ? <RankedFact key={current.token} question={current} busy={busy} save={save} />
        : <p>End of this round. Skipped questions stay open.</p>}
      <div className="fact-links">
        {current && <Button type="button" disabled={busy} onClick={() => advance(index + 1)}>Skip confirmation</Button>}
        <Button type="button" disabled={busy} onClick={() => dialog.current?.close()}>Back to interview</Button>
      </div>
    </dialog>
  </>;
}

import { createContext, useContext, useEffect, useId, useRef, useState } from 'react';
import { api } from '../api';
import type { ReviewPacket } from '../types';
import { lineHistory, sameTarget, type FeedbackResult, type FeedbackScope, type FeedbackTarget, type PacketHistory } from './feedback';

function editId(t: FeedbackTarget) { return 'edit-' + t.document + '-' + t.index; }

export function usePacketFeedback(initial: ReviewPacket, locked: boolean) {
  const [packet, setPacket] = useState(initial);
  const [events, setEvents] = useState<PacketHistory['events']>([]);
  const [versions, setVersions] = useState<PacketHistory['versions']>([]);
  const [target, setTarget] = useState<FeedbackTarget | null>(null);
  const [pending, setPending] = useState(false);
  const [announcement, setAnnouncement] = useState('');
  const [error, setError] = useState('');
  const inFlight = useRef(false);
  const resource = '/review-packets/' + encodeURIComponent(initial.job_id);
  useEffect(() => {
    const abort = new AbortController();
    api<PacketHistory>(resource + '/history', { signal: abort.signal }).then(history => {
      if (abort.signal.aborted) return;
      if (history.version !== initial.draft_version) throw new Error('This packet changed. Reload the queue.');
      // A local edit can finish before the initial history read.
      setEvents(existing => [...existing, ...history.events.filter(e => !existing.some(row => row.id === e.id))]);
      setVersions(existing => [...existing, ...history.versions.filter(v => !existing.some(row => row.id === v.id))]);
    }).catch(cause => { if (!abort.signal.aborted) setError(cause.message); });
    return () => abort.abort();
  }, [resource, initial.draft_version]);

  function close() {
    if (target) document.getElementById(editId(target))?.focus();
    setTarget(null);
  }
  async function send(action: 'feedback' | 'revert', body: object, focus: FeedbackTarget | null) {
    if (locked || inFlight.current) return;
    inFlight.current = true;
    setPending(true);
    setAnnouncement('');
    setError('');
    try {
      const result = await api<FeedbackResult>(resource + '/' + action, {
        method: 'POST', body: JSON.stringify({ ...body, expected_version: packet.draft_version }),
      });
      const changes = result.feedback.changes.length;
      const reason = result.feedback.changes.find(change => change.reason)?.reason;
      setAnnouncement(result.feedback.verdict === 'unsupported' ? 'Change refused. ' + (reason || '') :
        (result.feedback.verdict === 'reverted' ? 'Restored' : 'Revised') + ' ' + changes + (changes === 1 ? ' line.' : ' lines.'));
      setEvents(history => [result.feedback, ...history]);
      setPacket(result.packet);
      if (result.packet.draft_version !== packet.draft_version) {
        setVersions(history => [{ id: result.packet.draft_version, created_at: result.feedback.timestamp }, ...history]);
      }
      setTarget(null);
      if (focus) requestAnimationFrame(() => {
        const button = document.getElementById(editId(focus));
        const group = button?.closest('details');
        if (group) group.open = true;
        button?.focus();
      });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Unable to update this packet.');
    } finally {
      inFlight.current = false;
      setPending(false);
    }
  }
  return { packet, events, versions, target, pending, error, announcement, close, locked,
    begin: (next: FeedbackTarget) => { setTarget(next); setError(''); },
    revise: (unit: FeedbackTarget, instruction: string, scope: FeedbackScope) =>
      send('feedback', { target: unit, instruction, scope }, unit),
    revert: (version: string, unit: FeedbackTarget | null) => send('revert', { version, target: unit }, unit) };
}

export const FeedbackContext = createContext<ReturnType<typeof usePacketFeedback> | null>(null);

export function LineEditor({ document: doc, index }: FeedbackTarget) {
  const controller = useContext(FeedbackContext)!;
  const [instruction, setInstruction] = useState('');
  const [scope, setScope] = useState<FeedbackScope>('line');
  const field = useRef<HTMLInputElement>(null);
  const id = useId();
  const unit = { document: doc, index };
  const label = (doc === 'resume' ? 'resume line ' : 'cover sentence ') + (index + 1);
  const open = sameTarget(controller.target, unit);
  const { pending, packet, events, locked } = controller;
  const history = lineHistory(events, packet.feedback_base || packet.draft_version, unit);
  useEffect(() => { if (open) field.current?.focus(); }, [open]);

  function record({ event, change }: typeof history[number]) {
    const current = (doc === 'resume' ? packet.resume.lines : packet.cover_letter.sentences)[index]?.text;
    const sameBase = !event.previous_base_version || event.previous_base_version === event.base_version;
    return <div key={event.id} className="rv-unit-record">
      <strong>{change.verdict === 'unsupported' ? 'Change refused' : change.verdict === 'reverted' ? 'Reverted' : 'Accepted'}</strong>
      {change.before !== change.after && <div className="rv-unit-diff"><del>{change.before}</del> <ins>{change.after}</ins></div>}
      {change.reason && <p>{change.reason}</p>}
      {change.verdict === 'unsupported' && change.proposed && change.proposed !== change.alternative?.text &&
        <p>Proposed wording · {change.proposed}</p>}
      {change.alternative && <p>Checked alternative · {change.alternative.text}</p>}
      <small>{event.instruction} · <time dateTime={event.timestamp}>{new Date(event.timestamp).toLocaleString()}</time>
        {' · $' + change.cost_usd.toFixed(4)}</small>
      {change.claims.map((claim, i) => <small key={i}>{claim.text} · {claim.verdict || claim.kind} · {claim.fact_ids.join(', ')}</small>)}
      {sameBase && change.verdict !== 'unsupported' && change.before !== current &&
        <button className="rv-line-evidence" disabled={pending || locked}
          onClick={() => void controller.revert(event.previous_version, unit)}>Revert to before this change</button>}
    </div>;
  }

  return <div className="rv-line-editor">
    <button id={editId(unit)} className="rv-line-evidence" aria-label={'Edit ' + label} aria-expanded={open}
      disabled={pending || locked} onClick={() => {
        if (open) controller.close();
        else { setInstruction(''); setScope('line'); controller.begin(unit); }
      }}>Edit</button>
    {open && <form className="rv-feedback-form" aria-label={'Edit ' + label}
      onSubmit={e => { e.preventDefault(); if (instruction.trim()) void controller.revise(unit, instruction.trim(), scope); }}
      onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); if (!pending) controller.close(); } }}>
      <label htmlFor={id}>Change this {doc === 'resume' ? 'line' : 'sentence'}</label>
      <input id={id} ref={field} value={instruction} maxLength={2000} required disabled={pending}
        onChange={e => setInstruction(e.target.value)} placeholder="Describe the change" />
      <div className="rv-feedback-chips">{['Shorter', 'More technical', 'More impact', 'Match the posting'].map(chip =>
        <button key={chip} type="button" disabled={pending} onClick={() => { setInstruction(chip); field.current?.focus(); }}>{chip}</button>)}</div>
      <label><input type="checkbox" checked={scope === 'document'} disabled={pending}
        onChange={e => setScope(e.target.checked ? 'document' : 'line')} /> Apply across the {doc === 'cover' ? 'letter' : 'resume'}</label>
      <div className="rv-feedback-actions"><button type="submit" disabled={pending || !instruction.trim()}>Revise</button>
        <button type="button" disabled={pending} onClick={controller.close}>Cancel</button></div>
    </form>}
    {history.length > 0 && record(history[0])}
    {history.length > 1 && <details className="rv-evidence"><summary>Earlier feedback ({history.length - 1})</summary>
      {history.slice(1).map(record)}</details>}
  </div>;
}

export function PacketVersions() {
  const controller = useContext(FeedbackContext)!;
  const [version, setVersion] = useState('');
  if (controller.versions.length < 2) return null;
  const previous = controller.versions.filter(v => v.id !== controller.packet.draft_version);
  return <details className="rv-evidence rv-versions"><summary>Packet versions</summary>
    <label>Restore the whole packet <select value={version} onChange={e => setVersion(e.target.value)}>
      <option value="">Choose a previous version</option>
      {previous.map(v => <option key={v.id} value={v.id}>{new Date(v.created_at).toLocaleString()} · {v.id.slice(0, 8)}</option>)}
    </select></label>
    <button className="rv-line-evidence" disabled={controller.locked || controller.pending || !previous.some(v => v.id === version)}
      onClick={() => void controller.revert(version, null)}>Restore packet</button>
  </details>;
}

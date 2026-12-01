'use client';
import { useState } from 'react';

const reasons = ['Not interested in role', 'Company', 'Location', 'Salary', 'Too senior', 'Bad fit', 'Other'];
export function SkipReason({busy, onSave, onCancel}: {busy: boolean; onSave: (note: string) => void; onCancel: () => void}) {
  const [reason, setReason] = useState('');
  const [note, setNote] = useState('');
  return <fieldset disabled={busy} className="finder-group">
    <legend>Why skip this job?</legend>
    <div className="rv-pills finder-choices">{reasons.map(r => <button key={r} type="button"
      aria-pressed={reason === r} onClick={() => setReason(r)}>{r}</button>)}</div>
    <label className="finder-inline">Optional note <input maxLength={1800} value={note} onChange={e => setNote(e.target.value)} /></label>
    <div className="rv-actions"><button type="button" className="rv-skip" onClick={() => onSave([reason, note.trim()].filter(Boolean).join(' · '))}>Confirm skip</button>
      <button type="button" className="finder-new" onClick={onCancel}>Cancel</button></div>
  </fieldset>;
}

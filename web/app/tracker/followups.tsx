'use client';

import { useState } from 'react';
import { api } from '../api';

export type Followup = {
  application_id: string;
  company: string;
  role: string;
  status: string;
  next_action: string;
  due_date: string;
  sent_at: string | null;
  due: boolean;
};

function Reminder({item, refresh}: {item: Followup; refresh: () => void}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState(false);
  const [thankYou, setThankYou] = useState(false);
  const job = `${item.role} role at ${item.company}`;
  const draft = thankYou
    ? `Hi, thank you for taking the time to interview me for the ${job}. I appreciate your time and would be happy to answer any other questions.`
    : `Hi, ${item.sent_at ? 'I’m following up again about' : 'I applied for'} the ${job}. Is there an update on the hiring timeline?`;

  async function save(form?: FormData) {
    setPending(true);
    setError('');
    try {
      const path = '/tracker/follow-ups/' + encodeURIComponent(item.application_id);
      if (form) await api(path, {method: 'PUT', body: JSON.stringify(Object.fromEntries(form))});
      else await api(path + '/sent', {method: 'POST'});
      refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not save this reminder.'); }
    finally { setPending(false); }
  }

  return <details className="tracker-followup">
    <summary>
      <strong>{item.company} · {item.role}</strong>
      <span>{item.next_action} · {item.due && 'Due now · '}
        <time dateTime={item.due_date}>{new Date(item.due_date + 'T12:00:00').toLocaleDateString('en-US', {month: 'short', day: 'numeric', year: 'numeric'})}</time>
      </span>
    </summary>
    <form onSubmit={event => { event.preventDefault(); void save(new FormData(event.currentTarget)); }}>
      <label>Action
        <select defaultValue={item.next_action} name="next_action" key={item.next_action}>
          <option>Send follow-up</option><option>Wait for response</option><option>Check application status</option>
        </select>
      </label>
      <label>Reminder date
        <input type="date" required name="due_date" defaultValue={item.due_date} key={item.due_date} />
      </label>
      <button disabled={pending}>Save reminder</button>
    </form>
    {item.status === 'interview' && <label>
      <input type="checkbox" checked={thankYou} onChange={event => { setThankYou(event.target.checked); setCopied(false); }} />
      {' '}I finished the interview. Draft a thank-you.
    </label>}
    <div className="tracker-followup-draft">
      <textarea aria-label={`Follow-up draft for ${item.company}`} rows={3} readOnly value={draft} />
      <button type="button" onClick={async () => {
        try { await navigator.clipboard.writeText(draft); setCopied(true); }
        catch { setError('Could not copy this draft.'); }
      }}>{copied ? 'Copied' : 'Copy follow-up'}</button>
      <button type="button" disabled={pending} onClick={() => void save()}>I sent this</button>
    </div>
    {item.sent_at && <p>Last marked sent {new Date(item.sent_at).toLocaleDateString()}.</p>}
    {error && <p role="alert">{error}</p>}
  </details>;
}

export function ApplicationFollowups({items, refresh}: {items: Followup[]; refresh: () => void}) {
  const due = items.filter(item => item.due).length;
  return <details className="tracker-followups">
    <summary>Next actions · {due} due now · {items.length} active</summary>
    <p>Send drafts yourself, then mark them sent to check back in five business days.</p>
    {items.map(item => <Reminder key={item.application_id} item={item} refresh={refresh} />)}
  </details>;
}

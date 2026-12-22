import { useEffect, useRef, useState } from 'react';
import { api, screenshotUrl } from '../api';
import './receipts.css';

export type Summary = {
  id: string; application_id: string; company: string; role: string; mode: 'live' | 'dry_run';
  final_status: string; finished_at: string; flag_count: number;
};
type Flag = { field_id: string | null; note: string };
type Value = string | string[] | null;
type Receipt = Omit<Summary, 'flag_count'> & {
  approved_at: string; dispatched_at: string | null; reason: string | null;
  posting_url: string; apply_url: string; final_url: string | null;
  evidence: { kind?: string; text?: string; application_id?: string; url?: string };
  screenshot: { sha256: string } | null; attachment_mode: string | null;
  attachments: { filename: string; role: string; sha256: string; readback?: boolean }[];
  fields: { id: string; label: string; step?: string; approved_value: Value; readback_value: Value;
    readback_status: string | null; source: string | null; needs_review: boolean | null }[];
  flags: Flag[];
};

const date = (stamp: string) => new Date(stamp).toLocaleString(undefined, {dateStyle: 'medium', timeStyle: 'medium'});
const value = (v: Value) => (Array.isArray(v) ? v.join(', ') : v) || '—';
const mode = (item: Pick<Summary, 'mode'>) => item.mode === 'dry_run' ? 'Dry run · Not sent' : 'Live';

export function ReceiptList({ items, open }: { items: Summary[]; open: (item: Summary) => void }) {
  return <section className="receipt-list" id="receipts" aria-label="Submission receipts">
    <h2>Submission receipts <span>{items.length}</span></h2>
    {items.map(item => <button key={item.id} onClick={() => open(item)} aria-haspopup="dialog">
      <strong>{item.company}</strong><span>{item.role}</span>
      <time dateTime={item.finished_at}>{date(item.finished_at)}</time>
      <span>{item.mode === 'dry_run' ? mode(item) : item.final_status.replaceAll('_', ' ')}
        {!!item.flag_count && <b> · Flagged</b>}</span><span aria-hidden>→</span>
    </button>)}
  </section>;
}

function Address({ label, url }: { label: string; url?: string | null }) {
  return <div><dt>{label}</dt><dd>{url && /^https?:\/\//i.test(url)
    ? <a href={url} target="_blank" rel="noreferrer">{url}</a> : url || 'Unavailable'}</dd></div>;
}

function Details({ item, refresh }: { item: Receipt; refresh: () => void }) {
  const [flags, setFlags] = useState(item.flags);
  const [editing, setEditing] = useState<string | null>();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const path = '/tracker/receipts/' + item.id;

  async function record(field_id: string | null, note: FormDataEntryValue | null) {
    setSaving(true);
    setError('');
    try {
      setFlags(await api<Flag[]>(path + '/flags', {method: 'POST', body: JSON.stringify({field_id, note})}));
      setEditing(undefined);
      refresh();
    } catch {
      setError('Could not save this flag. Try again.');
    } finally {
      setSaving(false);
    }
  }

  function flag(id: string | null) {
    const saved = flags.find(f => f.field_id === id);
    if (saved) return <p className="receipt-flag">Flagged{saved.note && ' · ' + saved.note}</p>;
    if (editing !== id) return <button disabled={saving} onClick={() => { setEditing(id); setError(''); }}>Flag mistake</button>;
    return <form onSubmit={e => { e.preventDefault(); void record(id, new FormData(e.currentTarget).get('note')); }}>
      <input name="note" autoFocus maxLength={1000} aria-label="Mistake note" placeholder="Optional note" />
      <button disabled={saving}>Save flag</button>
      <button type="button" disabled={saving} onClick={() => setEditing(undefined)}>Cancel</button>
      {error && <span role="alert">{error}</span>}
    </form>;
  }

  const shot = screenshotUrl(path + '/screenshot');
  return <>
    <div className="receipt-bar"><strong>{mode(item)}</strong>{flag(null)}</div>
    <p>{item.final_status === 'dry_run_filled' ? 'Form filled' : item.final_status.replaceAll('_', ' ')}
      {item.reason && item.reason !== 'Filled, not submitted (dry run)' && ' · ' + item.reason}</p>
    <dl className="receipt-times">
      <div><dt>Approved</dt><dd>{date(item.approved_at)}</dd></div>
      <div><dt>Dispatched</dt><dd>{item.dispatched_at ? date(item.dispatched_at) : 'No dispatch recorded'}</dd></div>
      <div><dt>Finished</dt><dd>{date(item.finished_at)}</dd></div>
    </dl>
    <dl>
      <Address label="Posting" url={item.posting_url} />
      {item.apply_url !== item.posting_url && <Address label="Application" url={item.apply_url} />}
      <Address label="Final page" url={item.final_url} />
    </dl>
    {item.evidence.kind && <section><h3>Confirmation</h3>
      <p>{item.evidence.kind.replaceAll('_', ' ')} {item.evidence.application_id}</p>
      {item.evidence.url !== item.final_url && item.evidence.url && <dl><Address label="Evidence" url={item.evidence.url} /></dl>}
      {item.evidence.text && <details><summary>Confirmation text</summary><p>{item.evidence.text}</p></details>}
    </section>}
    <h3>Form fields</h3>
    {item.fields.map(field => <section key={field.id} className="receipt-field">
      <div className="receipt-bar"><strong>{field.step && field.step + ' / '}{field.label}</strong>{flag(field.id)}</div>
      <dl>
        <div><dt>Approved</dt><dd>{value(field.approved_value)}</dd></div>
        <div><dt>Read back · {field.readback_status || 'unavailable'}</dt><dd>{value(field.readback_value)}</dd></div>
      </dl>
      <small>Source · {field.source?.replaceAll('_', ' ') || 'Unknown'}{field.needs_review && ' · Needs review'}</small>
    </section>)}
    <h3>Attachments</h3>
    {!item.attachments.length && <p>No attachments recorded.</p>}
    {item.attachments.map((file, index) => <details key={index}>
      <summary>{file.readback ? item.attachment_mode === 'placeholder' ? 'Placeholder' : 'Read back' : 'Approved'} · {file.role} · {file.filename}</summary>
      <small>SHA-256 · {file.sha256}</small>
    </details>)}
    <h3>Screenshot</h3>
    {item.screenshot ? <a href={shot} target="_blank" rel="noreferrer">
      <img src={shot} alt="Open full application screenshot" /></a> : <p>No screenshot captured.</p>}
  </>;
}

export function ReceiptPanel({ item, close, refresh }: { item: Summary; close: () => void; refresh: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [receipt, setReceipt] = useState<Receipt>();
  const [error, setError] = useState('');
  useEffect(() => {
    const panel = dialog.current!;
    panel.showModal();
    const controller = new AbortController();
    api<Receipt>('/tracker/receipts/' + item.id, {signal: controller.signal}).then(setReceipt)
      .catch(() => { if (!controller.signal.aborted) setError('Could not open this receipt.'); });
    return () => { controller.abort(); panel.close(); };
  }, [item.id]);
  return <dialog ref={dialog} className="receipt-panel" aria-labelledby="receipt-title" onCancel={close}>
    <header className="receipt-bar"><div><span className="tracker-eyebrow">Submission receipt</span>
      <h2 id="receipt-title">{item.company}</h2><p>{item.role}</p></div>
      <button onClick={close}>Close ×</button></header>
    {error ? <p role="alert">{error}</p> : receipt ? <Details item={receipt} refresh={refresh} /> : <p>Loading receipt…</p>}
  </dialog>;
}

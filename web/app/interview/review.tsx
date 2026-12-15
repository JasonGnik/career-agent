import { useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { ArrowLeft, ArrowRight, Pencil, Search } from 'lucide-react';
import { api } from '../api';
import { CallCost } from './call-cost';
import { displayValue, FieldEditor, type Intake } from './intake-fields';

export function Review({ data, update }: { data: Intake; update: (data: Intake) => void }) {
  const router = useRouter();
  const [editing, setEditing] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<'all' | 'required' | 'manual'>('all');
  const dialog = useRef<HTMLDialogElement>(null);
  const required = new Set([...data.missing, ...Object.keys(data.issues)]);
  const years = data.values['years.experience'];
  const stretch = data.values['years.stretch'];
  const query = search.trim().toLowerCase();
  const groups = new Map<string, string[]>();
  let count = 0;
  for (const [id, field] of Object.entries(data.fields)) {
    if (id === 'skip' || id === 'company_history_tags') continue;
    if (id === 'cover_letter_voice' && data.values.cover_letters !== true) continue;
    count++;
    if (filter === 'required' && !required.has(id) || filter === 'manual' && !data.manual.includes(id)) continue;
    if (![field.label, field.group, displayValue(data, id)].some(item => item.toLowerCase().includes(query))) continue;
    if (!groups.has(field.group)) groups.set(field.group, []);
    groups.get(field.group)!.push(id);
  }

  useEffect(() => {
    if (editing) dialog.current?.showModal();
    else dialog.current?.close();
  }, [editing]);

  async function save(value?: unknown) {
    setBusy(true);
    setError('');
    try {
      const body = JSON.stringify(editing ? { edits: { [editing]: value } } : { confirm: true });
      const next = await api<Intake>('/profile/intake', { method: 'POST', body });
      update(next);
      if (editing) {
        setEditing(undefined);
        if (filter === 'manual' && !next.manual.length ||
          filter === 'required' && !next.missing.length && !Object.keys(next.issues).length) setFilter('all');
      } else if (next.confirmed) router.push('/apply');
      else setError('Your draft changed. Check the remaining fields before confirming.');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save. Try again.');
    } finally {
      setBusy(false);
    }
  }

  function close() {
    setEditing(undefined);
    setError('');
  }

  return <div className="profile-review">
    <aside>
      <a href="#call"><ArrowLeft size={16} /> Back to call</a>
      <h1>Review your profile</h1>
      <CallCost />
      <p>Check your search criteria and application answers. Confirm to use them in Finder and Apply.</p>
      <label className="review-search"><Search size={16} />
        <input type="search" value={search} aria-label="Search profile" placeholder="Search profile"
          onChange={event => setSearch(event.target.value)} />
      </label>
      <div className="review-filters">
        {(['all', 'required', 'manual'] as const).map(key => {
          const [label, total] = {
            all: ['All fields', count], required: ['Needs an answer', required.size],
            manual: ['Left for review', data.manual.length],
          }[key];
          return <button key={key} aria-pressed={filter === key} disabled={!total} onClick={() => {
            setSearch('');
            setFilter(key);
            window.scrollTo(0, 0);
          }}>{label} <span>{total}</span></button>;
        })}
      </div>
      {!!data.manual.length && <small>The call left some details for you to fill in. Optional fields can stay blank.</small>}
      <button className="primary-button" disabled={busy || !!required.size} onClick={() => save()}>
        Confirm profile &amp; open Apply <ArrowRight size={16} />
      </button>
      {!editing && error && <p role="alert">{error}</p>}
      <a href="#missing">Job questions and confirmations <ArrowRight size={15} /></a>
    </aside>
    <div>
      {!groups.size && <p>No matches. Try another search or select all fields.</p>}
      {[...groups].map(([group, ids]) => <section key={group}>
        <h2>{group}</h2>
        {ids.map(id => {
          const field = data.fields[id];
          const issue = data.issues[id];
          return <button key={id} disabled={busy} className="review-row" data-required={required.has(id)}
            onClick={() => { setError(''); setEditing(id); }}>
            <span>{field.label}</span>
            <span>{id in data.values || id === 'salary_expectation' ? displayValue(data, id) : required.has(id) ? 'Add answer' : 'Optional'}
              {id === 'years.stretch' && typeof years === 'number' && typeof stretch === 'number' &&
                <small>Include jobs asking for up to {years + stretch} {years + stretch === 1 ? 'year' : 'years'}.</small>}
              {issue && <small>{issue}</small>}
              {data.resume_fields?.includes(id) && <small>From résumé</small>}
              {data.manual.includes(id) && <small>Left for review</small>}
              {field.reason && <small>Default · {field.reason}</small>}
            </span>
            <Pencil size={15} />
          </button>;
        })}
      </section>)}
      <button className="review-top" onClick={() => window.scrollTo(0, 0)}>Back to top</button>
    </div>
    <dialog ref={dialog} aria-label="Edit answer" onCancel={event => busy ? event.preventDefault() : close()}>
      {editing && <>
        {error && <p role="alert">{error}</p>}
        <FieldEditor key={editing} data={data} id={editing} save={save} close={close} busy={busy} />
      </>}
    </dialog>
  </div>;
}

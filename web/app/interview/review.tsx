import { useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { ArrowLeft, ArrowRight, Pencil, Search } from 'lucide-react';
import { api } from '../api';
import { displayValue, FieldEditor, InterviewCost, type Intake } from './intake-fields';

export function Review({ data, update }: { data: Intake; update: (data: Intake) => void }) {
  const router = useRouter();
  const [editing, setEditing] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<'all' | 'required' | 'skipped'>('all');
  const dialog = useRef<HTMLDialogElement>(null);
  const required = new Set([...data.missing, ...Object.keys(data.issues)]);
  const years = data.values['years.experience'];
  const stretch = data.values['years.stretch'];
  const query = search.trim().toLowerCase();
  const groups = new Map<string, string[]>();
  const fields = Object.entries(data.fields).filter(([id]) => {
    if (id === 'skip' || id === 'company_history_tags') return false;
    if (required.has(id)) return true;
    if (id === 'salary_expectation' && data.values.salary_depends) return false;
    if (id === 'families.wanted' || id === 'families.nearby') return !data.values.target_roles && (data.values[id] as string[])?.length;
    return true;
  });
  for (const [id, field] of fields) {
    if (filter === 'required' && !required.has(id) || filter === 'skipped' && !data.skipped.includes(id)) continue;
    if (![field.label, field.group, displayValue(data, id)].some(item => item.toLowerCase().includes(query))) continue;
    if (!groups.has(field.group)) groups.set(field.group, []);
    const ids = groups.get(field.group)!;
    if (id === 'target_roles') ids.unshift(id);
    else if (id === 'adjacent_roles') ids.splice(ids.includes('target_roles') ? 1 : 0, 0, id);
    else ids.push(id);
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
        if (filter === 'skipped' && !next.skipped.length ||
          filter === 'required' && !next.missing.length && !Object.keys(next.issues).length) setFilter('all');
      } else if (next.confirmed) router.push('/finder?view=applications');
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
      <a href="#interview"><ArrowLeft size={16} /> Back to interview</a>
      <h1>Review your profile</h1>
      <p>Check your search criteria and application answers. Confirm to see your search plan.</p>
      <InterviewCost data={data} />
      <label className="review-search"><Search size={16} />
        <input type="search" value={search} aria-label="Search profile" placeholder="Search profile"
          onChange={event => setSearch(event.target.value)} />
      </label>
      <div className="review-filters">
        {(['all', 'required', 'skipped'] as const).map(key => {
          const [label, count] = {
            all: ['All fields', fields.length], required: ['Needs an answer', required.size],
            skipped: ['Skipped', data.skipped.length],
          }[key];
          return <button key={key} aria-pressed={filter === key} disabled={!count} onClick={() => {
            setSearch('');
            setFilter(key);
            window.scrollTo(0, 0);
          }}>{label} <span>{count}</span></button>;
        })}
      </div>
      {groups.size > 1 && <select className="review-jump" aria-label="Jump to section" value=""
        onChange={event => document.getElementById(event.target.value)?.focus()}>
        <option value="" disabled>Jump to section…</option>
        {[...groups.keys()].map((group, index) => <option key={group} value={'section-' + index}>{group}</option>)}
      </select>}
      {!!data.skipped.length && <small>You can add skipped details here. Optional fields can stay blank.</small>}
      <button className="primary-button" disabled={busy || !!required.size} onClick={() => save()}>
        Confirm profile &amp; see plan <ArrowRight size={16} />
      </button>
      {!editing && error && <p role="alert">{error}</p>}
      <a href="#missing">Job questions and confirmations <ArrowRight size={15} /></a>
    </aside>
    <div>
      {!groups.size && <p>No matches. Try another search or select all fields.</p>}
      {[...groups].map(([group, ids], index) => <section key={group} id={'section-' + index} tabIndex={-1}>
        <h2>{group}</h2>
        {ids.map(id => {
          const field = data.fields[id];
          const issue = data.issues[id];
          return <button key={id} disabled={busy} className="review-row" data-required={required.has(id)}
            onClick={() => { setError(''); setEditing(id); }}>
            <span>{field.label}</span>
            <span>{id in data.values ? displayValue(data, id) : required.has(id) ? 'Add answer' : 'Optional'}
              {id === 'years.stretch' && typeof years === 'number' && typeof stretch === 'number' &&
                <small>Include jobs asking for up to {years + stretch} {years + stretch === 1 ? 'year' : 'years'}.</small>}
              {issue && <small>{issue}</small>}
              {data.resume_fields?.includes(id) && <small>From résumé</small>}
              {data.skipped.includes(id) && <small>Skipped</small>}
              {id === 'adjacent_roles' && !field.reason && <small>Suggested matches. Remove any you don’t want to search for.</small>}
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

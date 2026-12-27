import { useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { ArrowLeft, ArrowRight, Pencil, Search } from 'lucide-react';
import { api } from '../api';
import { LetterPolicy } from '../letter-policy';
import { displayValue, FieldEditor, type Intake } from './intake-fields';
import { CoverTemplate } from './cover-template';
import { WeeklyTarget } from './weekly-target';

function unanswered(data: Intake) {
  const optional = [...data.optional, ...data.skipped].filter(id =>
    !(id in data.values) && !(id === 'salary_expectation' && data.values.salary_depends));
  return new Set([...data.missing, ...Object.keys(data.issues), ...optional]
    .filter(id => !id.startsWith('form_')).map(id => id === 'period' ? 'picks' : id));
}

export function Review({ data, update }: { data: Intake; update: (data: Intake) => void }) {
  const router = useRouter();
  const [editing, setEditing] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [letterDirty, setLetterDirty] = useState(false);
  const [error, setError] = useState('');
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<'all' | 'unanswered'>('all');
  const dialog = useRef<HTMLDialogElement>(null);
  const required = new Set([...data.missing, ...Object.keys(data.issues)]);
  const pending = unanswered(data);
  const years = data.values['years.experience'];
  const stretch = data.values['years.stretch'];
  const query = search.trim().toLowerCase();
  const groups = new Map<string, string[]>();
  const fields = Object.entries(data.fields).filter(([id]) => {
    if (id.startsWith('form_') || id === 'period' || id === 'skip' || id === 'company_history_tags') return false;
    if (required.has(id)) return true;
    if (id === 'salary_expectation' && data.values.salary_depends) return false;
    if (id === 'families.wanted' || id === 'families.nearby') return !data.values.target_roles && (data.values[id] as string[])?.length;
    return true;
  });
  const gaps = fields.filter(([id]) => pending.has(id));
  const requiredCount = gaps.filter(([id]) => required.has(id)).length;
  const priority = requiredCount ? gaps.filter(([id]) => required.has(id) && id !== 'picks').slice(0, 3)
    : gaps.filter(([id]) => ['linkedin_url', 'date_of_birth', 'eeo_pronouns'].includes(id));
  for (const [id, field] of fields) {
    if (filter === 'unanswered' && !pending.has(id)) continue;
    const group = id === 'picks' ? 'Weekly target' : id === 'application_story' ? 'Work examples' : field.group;
    const terms = id === 'picks' ? 'daily apply cap and automation' : id === 'cover_letters' ? 'cover letter template' : '';
    if (![field.label, group, terms, displayValue(data, id)].some(item => item.toLowerCase().includes(query))) continue;
    if (!groups.has(group)) groups.set(group, []);
    const ids = groups.get(group)!;
    if (id === 'target_roles') ids.unshift(id);
    else if (id === 'adjacent_roles') ids.splice(ids.includes('target_roles') ? 1 : 0, 0, id);
    else ids.push(id);
  }

  const sections = [...groups];
  const letters = sections.findIndex(([, ids]) => ids.includes('cover_letters'));
  if (letters >= 0 && groups.has('Weekly target')) {
    const [section] = sections.splice(letters, 1);
    sections.splice(sections.findIndex(([, ids]) => ids.includes('picks')) + 1, 0, section);
  }

  useEffect(() => {
    if (editing) dialog.current?.showModal();
    else dialog.current?.close();
  }, [editing]);

  useEffect(() => {
    if (location.hash === '#target') document.getElementById('target')?.scrollIntoView();
  }, []);

  async function save(value?: unknown) {
    setBusy(true);
    setError('');
    try {
      const body = JSON.stringify(editing ? { edits: { [editing]: value } } : { confirm: true });
      const next = await api<Intake>('/profile/intake', { method: 'POST', body });
      update(next);
      if (editing) {
        setEditing(undefined);
        if (!unanswered(next).size) setFilter('all');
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
      <label className="review-search"><Search size={16} />
        <input type="search" value={search} aria-label="Search profile" placeholder="Search profile"
          onChange={event => setSearch(event.target.value)} />
      </label>
      <div className="review-filters">
        {(['all', 'unanswered'] as const).map(key => {
          const [label, count] = {
            all: ['All fields', fields.length],
            unanswered: ['Unanswered', gaps.length],
          }[key];
          return <button key={key} aria-pressed={filter === key} disabled={!count} onClick={() => {
            setSearch('');
            setFilter(key);
            window.scrollTo(0, 0);
          }}>{label} <span>{count}</span></button>;
        })}
      </div>
      {!!gaps.length && <div className="review-gaps">
        <small>{requiredCount} required · {gaps.length - requiredCount} optional</small>
        {priority.map(([id, field]) => <button key={id} disabled={busy} onClick={() => setEditing(id)}>
          Add {id === 'linkedin_url' ? field.label : field.label.toLowerCase()}</button>)}
      </div>}
      {groups.size > 1 && <select className="review-jump" aria-label="Jump to section" value=""
        onChange={event => document.getElementById(event.target.value)?.focus()}>
        <option value="" disabled>Jump to section…</option>
        {sections.map(([group, ids], index) => <option key={group} value={ids.includes('picks') ? 'target' : 'section-' + index}>{group}</option>)}
      </select>}
      {data.fields.willing_any_location && <p>Confirming activates the selected standing answers{data.values.agree_acknowledgements
        ? ', including consent and certification answers' : ''}. <button type="button"
        onClick={() => { setFilter('all'); setSearch('Standing answers'); }}>Check rules</button></p>}
      {!!requiredCount && <small>Complete {requiredCount} required {requiredCount === 1 ? 'answer' : 'answers'} to confirm.</small>}
      <button className="primary-button" disabled={busy || letterDirty || !!required.size} onClick={() => save()}>
        Confirm profile &amp; see plan <ArrowRight size={16} />
      </button>
      <a href="#missing">Review unanswered job questions <ArrowRight size={14} /></a>
      {!editing && error && <p role="alert">{error}</p>}
    </aside>
    <div>
      {!groups.size && <p>No matches. Try another search or select all fields.</p>}
      {sections.map(([group, ids], index) => {
        const rows = ids.map(id => {
          if (id === 'picks') return <WeeklyTarget key={id} data={data} update={next => {
            update(next);
            if (!unanswered(next).size) setFilter('all');
          }} />;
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
              {id === 'adjacent_roles' && !field.reason && <small>Suggested matches. Remove any you don’t want to search for.</small>}
              {field.reason && <small>Default · {field.reason}</small>}
            </span>
            <Pencil size={15} />
          </button>;
        });
        return <section key={group} id={ids.includes('picks') ? 'target' : 'section-' + index} tabIndex={-1}>
          <h2>{group}</h2>
          {ids.some(id => id === 'cover_letters' || id === 'cover_letter_voice') ? <LetterPolicy onDirty={setLetterDirty}>
            {rows}
            <CoverTemplate template={data.cover_template ?? ''} onSaved={cover_template => update({ ...data, cover_template })} />
          </LetterPolicy> : rows}
        </section>;
      })}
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

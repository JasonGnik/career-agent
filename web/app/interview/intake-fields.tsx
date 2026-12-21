import { useState } from 'react';
import { Check, Plus, X } from 'lucide-react';
import { roleSuggestions } from '../finder/roles';

type Field = {
  label: string;
  group: string;
  kind: 'multi' | 'choice' | 'boolean' | 'number' | 'tiers' | 'limits' | 'list' | 'text';
  options: Record<string, string>;
  description: string;
  reason?: string;
  min?: number;
  max?: number;
  step?: number;
};
type Limit = { family: string; max_level: string };
export type Intake = {
  include_adjacent?: boolean;
  tap_step?: string;
  resume_warning?: string;
  suggestions?: string[];
  why_team?: string;
  cover_template?: string;
  model: string | null;
  question: { prompt: string; keys: string[]; index: number; total: number; round: number } | null;
  skipped: string[];
  answers: { prompt: string; keys: string[]; text: string }[];
  resume_name?: string | null;
  resume_fields?: string[];
  fields: Record<string, Field>;
  values: Record<string, unknown>;
  missing: string[];
  optional: string[];
  issues: Record<string, string>;
  changed?: string[];
  edited?: string[];
  confirmed: boolean;
};

export function displayValue({ fields, values }: Intake, key: string) {
  const field = fields[key];
  const value = values[key];
  const title = (code: string) => Object.hasOwn(field.options, code) ? field.options[code] : code;
  if (value == null) return 'Missing';
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (field.kind === 'tiers') return (value as string[][]).map(tier => tier.map(title).join(' + ')).join(' → ');
  if (field.kind === 'limits') return (value as Limit[]).map(limit =>
    fields['families.wanted'].options[limit.family] + ' up to ' + fields['levels.keep'].options[limit.max_level]
  ).join(', ') || 'None';
  if (Array.isArray(value)) return value.map(title).join(key === 'ranking.order' ? ' → ' : ', ') || 'None';
  if (key === 'pay.minimum_annual_usd' || key === 'salary_expectation') return '$' + Number(value).toLocaleString('en-US');
  return title(String(value));
}

function Options({ label, options, selected, choose }: {
  label: string; options: Field['options']; selected: string[]; choose: (value: string) => void;
}) {
  const [filter, setFilter] = useState('');
  const entries = Object.entries(options);
  const visible = entries.filter(([, title]) => title.toLowerCase().includes(filter.trim().toLowerCase()));
  return <>
    {entries.length > 15 && <input type="search" aria-label="Filter choices" placeholder="Filter choices"
      value={filter} onChange={e => setFilter(e.target.value)} />}
    <div className="intake-options" role="group" aria-label={label}>
      {!visible.length && <small>No matches. Try a shorter name.</small>}
      {visible.map(([id, title]) => <button type="button" key={id} onClick={() => choose(id)}
          aria-pressed={selected.includes(id)}>
          {selected.includes(id) && <Check size={14} />} {title}
        </button>)}
    </div>
  </>;
}

function Tiers({ field, value, change }: { field: Field; value: string[][]; change: (next: string[][]) => void }) {
  const [tier, setTier] = useState(0);
  const groups = value.length ? value : [[]];
  const active = Math.min(tier, groups.length - 1);
  return <>
    <p>Group places you like equally in the same tier.</p>
    <div className="intake-options">
      {groups.map((places, index) => <button type="button" key={index} aria-pressed={index === active}
        onClick={() => setTier(index)}>Tier {index + 1} · {places.map(id => field.options[id]).join(', ') || 'Add places'}</button>)}
      <button type="button" disabled={groups.some(group => !group.length)} onClick={() => {
        change([...groups, []]);
        setTier(groups.length);
      }}><Plus size={14} /> Next tier</button>
    </div>
    <Options label={field.label} options={field.options} selected={groups[active]} choose={id => {
      change(groups.map((group, index) => index === active && !group.includes(id)
        ? [...group, id] : group.filter(place => place !== id)));
    }} />
  </>;
}

function Limits({ fields, value, change }: { fields: Intake['fields']; value: Limit[]; change: (next: Limit[]) => void }) {
  const families = fields['families.wanted'].options;
  const levels = fields['levels.keep'].options;
  return <>
    <p>For example, “QA engineer up to Associate”.</p>
    {value.map((row, index) => {
      function edit(part: Partial<Limit>) {
        change(value.map((item, i) => i === index ? { ...item, ...part } : item));
      }
      return <div className="intake-limit" key={index}>
        <select required aria-label="Job family" data-career-choice={'family-' + index}
          value={row.family} onChange={e => edit({ family: e.target.value })}>
          <option value="">Choose family</option>
          {Object.entries(families).map(([id, title]) =>
            <option key={id} disabled={value.some(item => item !== row && item.family === id)} value={id}>{title}</option>)}
        </select>
        <select required aria-label="Highest level" data-career-choice={'level-' + index}
          value={row.max_level} onChange={e => edit({ max_level: e.target.value })}>
          <option value="">Up to…</option>
          {Object.entries(levels).map(([id, title]) => <option key={id} value={id}>{title}</option>)}
        </select>
        <button type="button" aria-label="Remove limit" onClick={() => change(value.filter(item => item !== row))}><X size={16} /></button>
      </div>;
    })}
    <button type="button" onClick={() => change([...value, { family: '', max_level: '' }])}><Plus size={14} /> Add limit</button>
  </>;
}

function TitleList({ label, value, other, suggestions, change }: {
  label: string; value: string; other: string[]; suggestions: string[]; change: (text: string) => void;
}) {
  const [active, setActive] = useState(-1);
  const lines = value.split('\n');
  const query = lines[active]?.trim();
  const selected = [...other, ...lines.filter((_, index) => index !== active).map(line => line.trim())];
  const matches = query ? roleSuggestions(suggestions, selected, query)
    .filter(row => !row.custom && row.value !== query) : [];
  function trackLine({ value, selectionStart }: HTMLTextAreaElement) {
    setActive(value.slice(0, selectionStart).split('\n').length - 1);
  }
  return <>
    <p>Enter one title per line.</p>
    <textarea aria-label={label} placeholder="One title per line" value={value}
      onSelect={event => trackLine(event.currentTarget)}
      onChange={event => { trackLine(event.currentTarget); change(event.target.value); }} />
    {matches.length > 0 && <div className="intake-options" role="group" aria-label="Role suggestions">
      {matches.map(({ value: title }) => <button type="button" key={title} onClick={() => {
        change(lines.with(active, title).join('\n'));
        setActive(-1);
      }}>{title}</button>)}
    </div>}
  </>;
}

export function FieldEditor({ data, id, save, close, busy }: {
  data: Intake; id: string; save: (value: unknown) => void; close: () => void; busy: boolean;
}) {
  const field = data.fields[id];
  const [value, change] = useState<unknown>(data.values[id]);
  const items = (value ?? []) as string[];
  const { kind, label, options } = field;
  const boolean = kind === 'boolean';
  const titles = id === 'target_roles' || id === 'adjacent_roles';
  const list = Array.isArray(value) ? value.join(titles ? '\n' : ', ') : String(value ?? '');
  const entries = kind === 'list' ? list.split(titles ? /\n/ : /[,\n]/).map(item => item.trim()).filter(Boolean) : [];
  function answer() {
    if (kind === 'tiers') return (value as string[][]).filter(group => group.length);
    if (kind === 'list') return entries;
    if (kind === 'number') return Number(value);
    return value;
  }
  return <form onSubmit={event => { event.preventDefault(); save(answer()); }}>
    <fieldset disabled={busy} className="intake-editor">
      <legend>{label}</legend>
      {id.startsWith('eeo_') && <button type="button" onClick={() => save('Decline to answer')}>Prefer not to say</button>}
      <p>{field.description}</p>
      {kind === 'number' && field.min != null && field.max != null &&
        <small>{field.min.toLocaleString('en-US')} to {field.max.toLocaleString('en-US')}{field.step !== 1 && field.step && ' in steps of ' + field.step.toLocaleString('en-US')}</small>}
      {field.reason && <p>Default · {field.reason}</p>}
      {kind === 'tiers' ? <Tiers field={field} value={(value ?? []) as string[][]} change={change} />
        : kind === 'limits' ? <Limits fields={data.fields} value={(value ?? []) as Limit[]} change={change} />
        : kind === 'multi' ? <>
          {id === 'ranking.order' && <p>Choose in order. {items.map(item => options[item]).join(' → ')}</p>}
          <Options label={label} options={options} selected={items} choose={item =>
            change(items.includes(item) ? items.filter(old => old !== item) : [...items, item])} />
        </> : kind === 'choice' || boolean ?
          <Options label={label} options={boolean ? { true: 'Yes', false: 'No' } : options}
            selected={[String(value)]} choose={item => change(boolean ? item === 'true' : item)} />
          : kind === 'number' ?
            <input type="number" aria-label={label} required value={String(value ?? '')} min={field.min}
              max={field.max} step={field.step} onChange={event => change(event.target.value)} />
          : kind === 'list' ? <>
            {id === 'adjacent_roles' && Array.isArray(data.values[id]) && data.values[id].length > 0 &&
              <Options label="Include suggestions" options={Object.fromEntries(data.values[id].map(title => [title, title]))}
                selected={entries} choose={item => change(entries.includes(item)
                  ? entries.filter(old => old !== item) : [...entries, item])} />}
            {titles ? <TitleList label={label} value={list} change={change} suggestions={data.suggestions ?? []}
              other={(data.values[id === 'target_roles' ? 'adjacent_roles' : 'target_roles'] ?? []) as string[]} />
              : <textarea aria-label={label} placeholder="Separate items with commas"
                value={list} onChange={event => change(event.target.value)} />}
          </> : id === 'start_date' || id === 'date_of_birth' ?
            <input type="date" required aria-label={label} value={String(value ?? '')} onChange={event => change(event.target.value)} />
          : <textarea aria-label={label} required value={String(value ?? '')} onChange={event => change(event.target.value)} />}
      <div className="intake-actions">
        <button type="submit" className="primary-button" disabled={value == null && kind !== 'list'}>Save answer</button>
        {(data.resume_fields?.includes(id) || (value != null && (id.startsWith('eeo_') || id === 'linkedin_url' ||
          field.group === 'Application answers' && id !== 'address_type'))) && <button type="button" onClick={() => save(null)}>Remove answer</button>}
        {data.edited?.includes(id) && <button type="button" onClick={() => save(null)}>Reset answer</button>}
        <button type="button" onClick={close}>Cancel</button>
      </div>
    </fieldset>
  </form>;
}

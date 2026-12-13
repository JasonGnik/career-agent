import { useState } from 'react';
import { ArrowUp, X } from 'lucide-react';
import { useDictation } from './dictate';

export type Field = {
  id: string; question: string; type: string; answer: string; fact_id: string | null; source?: string | null;
  resolution?: 'ask' | 'confirm' | 'resolved' | 'conflict' | 'declined';
  suggested_answer?: string | null; source_label?: string | null;
  conflicting_answers?: { answer: string; source: string; date: string }[];
};
export const workplaces = ['Remote', 'Hybrid', 'Onsite'];
const multi: Record<string, string[]> = {
  target_roles: ['Software Engineer', 'Product Manager', 'Data Analyst', 'AI Engineer', 'Solutions Engineer', 'QA Engineer'],
  locations: ['Chicago, IL', 'New York, NY', 'San Francisco Bay Area', 'Seattle, WA', 'Austin, TX'],
  workplace_types: workplaces,
};

export function items(answer: string) {
  return answer.split(';').map(item => item.trim()).filter(Boolean);
}

type Preset = [label: string, value: string];

function startDates(): Preset[] {
  const now = new Date();
  const year = now.getFullYear(), month = now.getMonth(), day = now.getDate();
  const date = (offset: number, d: number) => new Date(Date.UTC(year, month + offset, d)).toISOString().slice(0, 10);
  const nextMonthDays = new Date(year, month + 2, 0).getDate();
  return [['Immediately', date(0, day)], ['2 weeks', date(0, day + 14)], ['1 month', date(1, Math.min(day, nextMonthDays))]];
}

function choices(id: string, type: string): Preset[] {
  if (id === 'salary_floor') return [60, 80, 100, 120, 150, 200].map(k => ['$' + k + 'k', String(k * 1000)]);
  if (id === 'daily_apply_cap') return ['5', '10', '20'].map(n => [n, n]);
  if (id === 'start_date') return startDates();
  if (type === 'yes_no') return [['Yes', 'yes'], ['No', 'no']];
  return [];
}

export function Reply({ field, busy, send }: {
  field: Field; busy: boolean; send: (value: string) => void;
}) {
  const { id, question, type } = field;
  const answer = field.suggested_answer ?? field.answer;
  const [changing, setChanging] = useState(false);
  const options = multi[id];
  const presets = choices(id, type);
  const [selected, setSelected] = useState(() => options ? items(answer) : []);
  const [text, setText] = useState(options ? '' : answer);
  const { recording, mic } = useDictation(text, setText);
  const unique = (value: string) => !selected.some(item => item.toLowerCase() === value.toLowerCase());
  const values = [...selected, ...items(text).filter(unique)];
  const reply = options ? values.join('; ') || (answer ? 'none' : '') : text.trim();
  const number = type === 'number' || type === 'salary';
  const inputType = number ? 'number' : type === 'phone' ? 'tel' : type === 'list' ? 'text' : type;
  const voice = !number && type !== 'date';
  const props = {
    'aria-label': 'Your answer', value: text, maxLength: 4000, readOnly: recording,
    placeholder: options ? 'Add another…' : 'Type your answer…',
    onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setText(event.target.value),
  };

  if (field.resolution === 'confirm' && answer && !changing) {
    return <fieldset className="reply" disabled={busy} aria-label={question}>
      <p>{field.source_label === 'Apply profile' ? 'You previously provided this in your application profile.'
        : 'Suggested by ' + (field.source_label || 'your profile') + '.'} Confirm before using it.</p>
      <strong>{answer}</strong>
      <div className="reply-pills">
        <button type="button" onClick={() => send(answer)}>Confirm</button>
        <button type="button" onClick={() => setChanging(true)}>Change</button>
      </div>
    </fieldset>;
  }

  return <form onSubmit={event => {
    event.preventDefault();
    if (!busy && !recording && reply && reply.length <= 4000) send(reply);
  }}>
    <fieldset className="reply" disabled={busy} aria-label={question}>
      {options && <div className="reply-pills">
        {[...selected, ...options.filter(unique)].map(value => {
          const active = selected.includes(value);
          return <button type="button" key={value} aria-pressed={active}
            onClick={() => setSelected(active ? selected.filter(item => item !== value) : [...selected, value])}>
            {value}{active && <X size={13} aria-hidden />}
          </button>;
        })}
      </div>}
      {presets.length > 0 && <div className="reply-pills">
        {presets.map(([label, value]) => <button type="button" key={value}
          aria-pressed={text === value} onClick={() => send(value)}>{label}</button>)}
      </div>}
      {type !== 'yes_no' && <div className="reply-compose">
        {type === 'story' ? <textarea {...props} rows={3} />
          : <input {...props} type={inputType} min={number ? 0 : undefined} max={type === 'salary' ? 300000 : undefined} />}
        <div className="reply-send">
          {voice && mic()}
          <button type="submit" disabled={recording || !reply || reply.length > 4000}>
            {busy ? 'Saving…' : 'Send answer'} <ArrowUp size={15} aria-hidden />
          </button>
        </div>
      </div>}
      {reply.length > 4000 && <p role="alert">Please shorten your answer to 4,000 characters.</p>}
    </fieldset>
  </form>;
}

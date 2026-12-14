import { Button } from '@ui-sdk/react/button';
import { Input } from '@ui-sdk/react/input';
import { Textarea } from '@ui-sdk/react/textarea';
import { useState } from 'react';
import { ArrowUp, X } from 'lucide-react';
import { NamePreview, type useVoiceInterview } from './voice-interview';
import { splitName } from './voice';
import { useDictation } from './dictate';

export type Field = { id: string; question: string; type: string; answer: string; fact_id: string | null; source?: string | null };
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

export function Reply({ field, busy, send, voice }: {
  voice?: ReturnType<typeof useVoiceInterview>; field: Field; busy: boolean; send: (value: string) => void;
}) {
  const { id, question, answer, type } = field;
  const options = multi[id];
  const presets = choices(id, type);
  const [selected, setSelected] = useState(() => options ? items(answer) : []);
  const [text, setText] = useState(options ? '' : answer);
  const { recording, mic } = useDictation(text, setText);
  const unique = (value: string) => !selected.some(item => item.toLowerCase() === value.toLowerCase());
  const values = [...selected, ...items(text).filter(unique)];
  const isName = id === 'legal_name';
  const reply = isName ? text : options ? values.join('; ') || (answer ? 'none' : '') : text.trim();
  const valid = isName ? !!splitName(reply) : !!reply && reply.length <= 4000;
  const canSend = !voice?.active && !busy && !recording && valid;
  const number = type === 'number' || type === 'salary';
  const inputType = number ? 'number' : type === 'phone' ? 'tel' : type === 'list' ? 'text' : type;
  const dictate = !voice?.active && (type === 'story' ||
    ['city', 'target_roles', 'locations', 'workplace_types'].includes(id));
  const props = {
    'aria-label': 'Your answer', value: text, maxLength: isName ? undefined : 4000, readOnly: recording,
    placeholder: options ? 'Add another…' : 'Type your answer…',
    onValueChange: (value: string) => { voice?.end(); setText(value); },
  };

  return <form onSubmit={event => {
    event.preventDefault();
    if (canSend) send(reply);
  }}>
    {!recording && voice?.controls}
    <fieldset className="reply" disabled={busy} aria-label={question}>
      {options && <div className="reply-pills">
        {[...selected, ...options.filter(unique)].map(value => {
          const active = selected.includes(value);
          return <Button type="button" key={value} aria-pressed={active}
            onClick={() => setSelected(active ? selected.filter(item => item !== value) : [...selected, value])}>
            {value}{active && <X size={13} aria-hidden />}
          </Button>;
        })}
      </div>}
      {presets.length > 0 && <div className="reply-pills">
        {presets.map(([label, value]) => <Button type="button" key={value}
          aria-pressed={text === value} onClick={() => send(value)}>{label}</Button>)}
      </div>}
      {type !== 'yes_no' && <div className="reply-compose">
        {isName ? <Textarea {...props} rows={1} onKeyDown={event => {
          if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
            event.preventDefault();
            event.currentTarget.form?.requestSubmit();
          }
        }} /> : type === 'story' ? <Textarea {...props} rows={3} />
          : <Input {...props} type={inputType} min={number ? 0 : undefined} max={type === 'salary' ? 300000 : undefined} />}
        <div className="reply-send">
          {dictate && mic()}
          <Button type="submit" disabled={!canSend}>
            {busy ? 'Saving…' : 'Send answer'} <ArrowUp size={15} aria-hidden />
          </Button>
        </div>
      </div>}
      {isName && !voice?.active && <NamePreview answer={reply} />}
      {!isName && reply.length > 4000 && <p role="alert">Please shorten your answer to 4,000 characters.</p>}
    </fieldset>
  </form>;
}

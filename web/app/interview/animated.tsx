import * as Slider from '@radix-ui/react-slider';
import { addDays, addMonths, addWeeks, eachDayOfInterval, endOfMonth, format, isBefore, isSameDay, parseISO, startOfMonth, startOfToday } from 'date-fns';
import { ChevronLeft, ChevronRight, Minus, Pause, Play, Plus, X } from 'lucide-react';
import { AnimatePresence, LayoutGroup, motion, useReducedMotion } from 'motion/react';
import { useEffect, useId, useRef, useState } from 'react';
import { api } from '../api';
import { LetterImport } from '../letter-import';
import type { FinderOptions } from '../types';
import type { Control } from './choices';
import './animated.css';

export const spring = { type: 'spring', stiffness: 420, damping: 32, mass: .8 } as const;

export function Segment({ options, value, onChange }: {
  options: Record<string, string>; value: string; onChange: (value: string) => void;
}) {
  const id = useId();
  return <div className="tap-segment">
    {Object.entries(options).map(([key, label]) => (
      <button type="button" key={key} data-pick aria-pressed={key === value} onClick={() => onChange(key)}>
        {key === value && <motion.span layoutId={id} transition={spring} />}
        {label}
      </button>
    ))}
  </div>;
}

const trades = [
  ['Welder', 'Fabricator', 'Pipefitter', 'Welding Inspector'],
  ['Electrician', 'Electrical Technician', 'Maintenance Electrician'],
  ['Mechanic', 'Maintenance Technician', 'Field Service Technician'],
  ['Chef', 'Cook', 'Sous Chef', 'Kitchen Manager'],
  ['Interpreter', 'Translator', 'Localization Specialist'],
];

const fullTitles: Record<string, string> = {
  'full stack': 'Full Stack Engineer', 'back end': 'Backend Engineer', 'front end': 'Frontend Engineer',
  'data platform': 'Data Platform Engineer', 'distributed systems': 'Distributed Systems Engineer',
  'business intelligence': 'Business Intelligence Analyst', 'machine learning': 'Machine Learning Engineer',
  'implementation': 'Implementation Specialist', 'onboarding': 'Onboarding Specialist',
  'product management': 'Product Manager', 'product marketing': 'Product Marketing Manager',
  'content marketing': 'Content Marketing Manager', 'growth marketing': 'Growth Marketing Manager',
};

function titleCase(words: string) {
  return fullTitles[words] ?? words.trim().split(' ').map(word => /^(ui|ux|qa|api|ai|hr|ml|bi|vp|rn|etl)$/i.test(word)
    ? word.toUpperCase() : word[0]?.toUpperCase() + word.slice(1)).join(' ');
}

function relatedTitles(groups: string[][], role: string) {
  const query = role.toLowerCase();
  const words = query.split(/\s+/);
  return groups.map(group => {
    const score = Math.max(...group.map(title => {
      const name = title.toLowerCase();
      if (name === query) return 100;
      if (name.includes(query)) return 50;
      return words.filter(word => word.length > 2 && name.includes(word)).length;
    }));
    return { score, group: group.filter(title => !/^(full-?stack|front-end|back-end|software engineer .+)$/i.test(title)) };
  }).filter(({ score }) => score > 0).sort((a, b) => b.score - a.score).flatMap(({ group }) => group);
}

export function Roles({ data, set }: Control) {
  const [groups, setGroups] = useState(trades);
  const [query, setQuery] = useState('');
  const [titles, setTitles] = useState((data.values.target_roles ?? []) as string[]);
  const [nearby, setNearby] = useState((data.values.adjacent_roles ?? []) as string[]);
  const [include, setInclude] = useState(data.include_adjacent ?? true);
  const [removed, setRemoved] = useState<string[]>([]);
  const id = useId();
  const reduced = useReducedMotion();
  useEffect(() => {
    const controller = new AbortController();
    api<FinderOptions>('/finder/options', { signal: controller.signal }).then(options => {
      const families = options.rule_schema.$defs.job_family.oneOf.map(family =>
        ((family as { 'x-title_words'?: string[] })['x-title_words'] ?? []).map(titleCase));
      setGroups([...Object.values(options.roles), ...families, ...trades]);
    }).catch(() => {});
    return () => controller.abort();
  }, []);

  const selected = [...titles, ...nearby];
  const typed = query.trim();
  const seed = typed || titles.at(-1) || String(data.values.current_title ?? '');
  const related = seed ? relatedTitles(groups, seed) : [];
  const base = seed.replace(/^(?:senior|lead|junior|associate|staff|principal)\s+/i, '');
  const variants = base.length >= 3 ? [base, 'Senior ' + base, 'Associate ' + base] : [];
  const suggestions = [...removed, ...(typed ? related : []), ...(data.suggestions ?? []), ...related, ...variants];
  const seen = new Set([...selected, typed].map(title => title.toLowerCase()));
  const choices = suggestions.filter(title => {
    const key = title.toLowerCase();
    if (!key || title.length > 120 || seen.has(key)) return false;
    seen.add(key);
    return true;
  }).slice(0, 8);
  const canAdd = typed && !selected.some(title => title.toLowerCase() === typed.toLowerCase());

  function change(targets: string[], adjacent: string[], text = '', enabled = include) {
    setTitles(targets);
    setNearby(adjacent);
    setQuery(text);
    setInclude(enabled);
    const pending = text.trim();
    const add = pending && ![...targets, ...adjacent].some(t => t.toLowerCase() === pending.toLowerCase());
    set({
      target_roles: add ? [...targets, pending] : targets,
      adjacent_roles: enabled ? adjacent : [],
      include_adjacent: enabled,
    });
  }

  function toggle(title: string) {
    if (selected.includes(title)) {
      setRemoved([title, ...removed.filter(t => t !== title)]);
      change(titles.filter(t => t !== title), nearby.filter(t => t !== title), query);
      return;
    }
    const input = typed.toLowerCase();
    const partial = related.some(role => role.toLowerCase().startsWith(input))
      && !related.some(role => role.toLowerCase() === input);
    const complete = canAdd && (!partial || variants.includes(title));
    const exact = complete ? [...titles, typed] : titles;
    if (include && exact.length) change(exact, [...nearby, title]);
    else change([...exact, title], nearby);
  }

  function chip(title: string, index: number, chosen: boolean) {
    const faded = !include && !titles.includes(title);
    return <motion.button type="button" className="pill" key={title} layoutId={title} layout="position"
      data-pick={chosen ? undefined : true} aria-pressed={chosen}
      aria-label={chosen ? 'Remove ' + title : title} onClick={() => toggle(title)}
      initial={{ opacity: 0, y: reduced ? 0 : 8 }} animate={{ opacity: faded ? .4 : 1, y: 0 }}
      transition={{ layout: spring, duration: .22, delay: chosen ? 0 : index * .03, ease: [.22, 1, .36, 1] }}>
      {title} {chosen ? <X size={15} /> : <Plus size={15} />}
    </motion.button>;
  }

  return <LayoutGroup id={id}>
    <div className="role-entry">
      <input aria-label="Job title" placeholder="Type a job title" maxLength={120} value={query}
        onChange={event => change(titles, nearby, event.target.value)}
        onKeyDown={event => {
          if (event.key === 'Enter' && canAdd && !event.nativeEvent.isComposing) {
            event.preventDefault();
            event.stopPropagation();
            change([...titles, typed], nearby);
          }
        }} />
      <button type="button" className="pill" disabled={!canAdd} onClick={() => change([...titles, typed], nearby)}>
        <Plus size={16} /> Add
      </button>
    </div>
    {choices.length > 0 && <div className="role-chips" role="group" aria-label="Related roles">
      {choices.map((title, i) => chip(title, i, false))}
    </div>}
    <motion.div className="role-chips role-blob" layout transition={spring} aria-live="polite">
      {selected.length ? selected.map((title, i) => chip(title, i, true)) : <small>Add a title to start your search.</small>}
    </motion.div>
    <Segment options={{ include: 'Include adjacent', exact: 'Exact only' }} value={include ? 'include' : 'exact'}
      onChange={mode => change(titles, nearby, query, mode === 'include')} />
  </LayoutGroup>;
}

function Range({ label, value, display, min, max, step = 1, ticks, glow = 0, onChange }: {
  label: string; value: number; display: string; min: number; max: number; step?: number;
  ticks: string[]; glow?: number; onChange: (value: number) => void;
}) {
  const thumb = useRef<HTMLSpanElement>(null);
  const reduced = useReducedMotion();
  function tick(next: number) {
    if (next === value) return;
    if (/Android/i.test(navigator.userAgent)) navigator.vibrate?.(8);
    if (!reduced) thumb.current?.animate([{ scale: '1.15' }, { scale: '1' }], { duration: 17, easing: 'steps(1, end)' });
    onChange(next);
  }
  return <div className="tap-range">
    <Slider.Root min={min} max={max} step={step} value={[value]} onValueChange={([next]) => tick(next)}
      onKeyDown={event => {
        if (event.shiftKey && event.key.startsWith('Arrow')) {
          event.preventDefault();
          const delta = ['ArrowUp', 'ArrowRight'].includes(event.key) ? 5 : -5;
          tick(Math.max(min, Math.min(max, value + delta * step)));
        }
      }}>
      <Slider.Track className="tap-track">
        <Slider.Range style={{ boxShadow: `0 0 ${6 + 18 * glow}px rgb(159 230 195 / ${.15 + .6 * glow})` }} />
      </Slider.Track>
      <Slider.Thumb ref={thumb} className="tap-thumb" aria-label={label} aria-valuetext={display} />
    </Slider.Root>
    <div className="tap-ticks" aria-hidden>{ticks.map(tick => <span key={tick}>{tick}</span>)}</div>
  </div>;
}

export function Pay({ data, set }: Control) {
  const value = Number(data.values['pay.minimum_annual_usd']);
  const display = '$' + value.toLocaleString('en-US');
  const previous = useRef(value);
  const reduced = useReducedMotion();
  const up = previous.current <= value;
  useEffect(() => { previous.current = value; }, [value]);
  return <>
    <div className="pay-digits" aria-hidden>
      {[...display].map((digit, index) => <span key={display.length - index}>
        <AnimatePresence initial={false} custom={up}>
          <motion.span key={digit} initial={{ y: reduced ? 0 : up ? '100%' : '-100%', opacity: 0 }}
            animate={{ y: 0, opacity: 1 }} variants={{ exit: (rising: boolean) => ({
              y: reduced ? 0 : rising ? '-100%' : '100%', opacity: 0,
            }) }} exit="exit" transition={{ duration: .16 }}>{digit}</motion.span>
        </AnimatePresence>
      </span>)}
    </div>
    <Range label="Annual pay floor" value={value} display={display} min={40000} max={250000} step={5000}
      glow={Math.max(0, (value - 150000) / 100000)} ticks={['$40k', '$250k']}
      onChange={amount => set({ 'pay.minimum_annual_usd': amount })} />
  </>;
}

const travel = ['t0_0', 't11_25', 't41_50', 't61_75', 't61_100'];
export function Travel({ data, set }: Control) {
  const value = Number(String(data.values['travel.cut_above']).split('_')[1]);
  return <>
    <div className="tap-amount" aria-hidden>{value}%</div>
    <Range label="Maximum travel" value={value} display={value + '%'} min={0} max={100} step={25}
      ticks={travel.map(code => code.split('_')[1] + '%')} onChange={percent =>
        set({ 'travel.cut_above': travel[percent / 25], 'travel.rank_lower_above': travel[percent / 25] })} />
  </>;
}

const ages = ['d1', 'd3', 'd7', 'd14', 'd30'];
const windows = ['24 hours', '3 days', '7 days', '14 days', '30 days'];
export function Recency({ data, set }: Control) {
  const age = String(data.values.posting_age);
  const index = ages.indexOf(age);
  const display = windows[index] ?? data.fields.posting_age.options[age];
  return <>
    <div className="tap-amount" aria-hidden>{display}</div>
    <Range label="Posting age" value={index < 0 ? 4 : index} display={display} min={0} max={4}
      ticks={['24h', '3d', '7d', '14d', '30d']} onChange={index => set({ posting_age: ages[index] })} />
  </>;
}

export function Pace({ data, set }: Control) {
  const value = Number(data.values.picks);
  const { min = 1, max = 1000, description } = data.fields.picks;
  const display = value + (value === 1 ? ' job' : ' jobs');
  return <>
    <div className="tap-stepper">
      <button type="button" aria-label="One fewer job" disabled={value <= min} onClick={() => set({ picks: value - 1 })}>
        <Minus size={18} />
      </button>
      <span className="tap-amount" aria-live="polite">{display}</span>
      <button type="button" aria-label="One more job" disabled={value >= max} onClick={() => set({ picks: value + 1 })}>
        <Plus size={18} />
      </button>
    </div>
    <Range label="Jobs to review" value={value} display={display} min={min} max={max}
      ticks={[String(min), String(max)]} onChange={picks => set({ picks })} />
    <Segment options={{ day: 'Per day', week: 'Per week' }} value={String(data.values.period)}
      onChange={period => set({ period })} />
    <small>{description}</small>
  </>;
}

const isoDate = (date: Date) => format(date, 'yyyy-MM-dd');

function Calendar({ date, onChange }: { date: string; onChange: (date: Date) => void }) {
  const today = startOfToday();
  const [cursor, setCursor] = useState(() => date && date >= isoDate(today) ? parseISO(date) : today);
  const month = startOfMonth(cursor);
  const days = eachDayOfInterval({ start: month, end: endOfMonth(month) });
  const current = useRef<HTMLButtonElement>(null);
  function move(next: Date) {
    setCursor(isBefore(next, today) ? today : next);
  }
  return <div className="tap-calendar">
    <div>
      <button type="button" aria-label="Previous month" disabled={isSameDay(month, startOfMonth(today))}
        onClick={() => move(addMonths(cursor, -1))}><ChevronLeft size={18} /></button>
      <strong aria-live="polite">{format(cursor, 'MMMM yyyy')}</strong>
      <button type="button" aria-label="Next month" onClick={() => move(addMonths(cursor, 1))}><ChevronRight size={18} /></button>
    </div>
    <section aria-label="Choose a start date" onKeyDown={event => {
      const offsets: Record<string, number> = { ArrowUp: -7, ArrowDown: 7, ArrowLeft: -1, ArrowRight: 1 };
      if (!offsets[event.key]) return;
      event.preventDefault();
      move(addDays(cursor, offsets[event.key]));
      requestAnimationFrame(() => current.current?.focus());
    }}>
      {['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa'].map(day => <small key={day}>{day}</small>)}
      {days.map((day, i) => <button key={isoDate(day)} type="button" aria-label={format(day, 'EEEE, MMMM d, yyyy')}
        aria-pressed={isoDate(day) === date} disabled={isBefore(day, today)}
        ref={isSameDay(day, cursor) ? current : null} tabIndex={isSameDay(day, cursor) ? 0 : -1}
        style={{ gridColumnStart: i ? undefined : day.getDay() + 1 }}
        onClick={() => { move(day); onChange(day); }}>{i + 1}</button>)}
    </section>
  </div>;
}

export function Start({ data, set }: Control) {
  const today = startOfToday();
  const date = String(data.values.start_date ?? '');
  const notice = String(data.values.notice_period ?? '');
  const count = Number(notice.match(/^(\d+) weeks?$/i)?.[1]);
  const [weeks, setWeeks] = useState(count >= 1 && count <= 12 ? count : 2);
  const [mode, setMode] = useState(!date ? '' : date === isoDate(today) ? 'now' :
    count === weeks && isoDate(addWeeks(today, count)) === date ? 'weeks' : 'date');
  function chooseWeeks(n: number) {
    setWeeks(n);
    set({ start_date: isoDate(addWeeks(today, n)), notice_period: n === 1 ? '1 week' : n + ' weeks' });
  }
  return <>
    <div className="start-options">
      {Object.entries({ now: 'Immediately', date: 'On a date', weeks: 'In N weeks' }).map(([key, label]) =>
        <button key={key} type="button" data-pick className="pill" aria-pressed={key === mode} onClick={() => {
          setMode(key);
          if (key === 'now') set({ start_date: isoDate(today), notice_period: 'Immediately' });
          if (key === 'weeks') chooseWeeks(weeks);
          if (key === 'date' && mode !== 'date') set({ start_date: null, notice_period: null });
        }}>{label}</button>)}
    </div>
    {mode === 'date' && <Calendar date={date} onChange={day => set({
      start_date: isoDate(day), notice_period: 'Available ' + format(day, 'MMMM d, yyyy'),
    })} />}
    {mode === 'weeks' && <div className="tap-stepper">
      <button type="button" aria-label="One week less" disabled={weeks <= 1} onClick={() => chooseWeeks(weeks - 1)}>
        <Minus size={18} />
      </button>
      <strong aria-live="polite">{notice}</strong>
      <button type="button" aria-label="One week more" disabled={weeks >= 12} onClick={() => chooseWeeks(weeks + 1)}>
        <Plus size={18} />
      </button>
    </div>}
    {date && <small aria-live="polite">Available {format(parseISO(date), 'MMMM d, yyyy')}</small>}
  </>;
}

const samples = [
  { company: '{Company}', role: '{Role}', why_team: '{Why this team}' },
  { company: 'Canopy', role: 'Product Designer' },
  { company: 'Northstar Labs', role: 'Data Analyst' },
  { company: 'Arc', role: 'Software Engineer' },
];

export function Letter({ data, set }: Control) {
  const [template, setTemplate] = useState(data.cover_template);
  const [index, setIndex] = useState(0);
  const [paused, setPaused] = useState(false);
  const reduced = useReducedMotion();
  const job = samples[index];
  const sample = { ...job, why_team: job.why_team ?? data.why_team?.replaceAll('{company}', job.company) };
  const advance = () => setIndex(n => (n + 1) % samples.length);
  useEffect(() => {
    if (paused || reduced) return;
    const timer = window.setInterval(advance, 3000);
    return () => window.clearInterval(timer);
  }, [paused, reduced]);
  return <>
    <div className="sample-controls">
      <button type="button" className="pill" aria-label="Show next sample job" onClick={advance}>
        {index ? sample.role + ' · ' + sample.company : 'Letter template'} <ChevronRight size={16} />
      </button>
      {!reduced && <button type="button" aria-label={paused ? 'Play samples' : 'Pause samples'} onClick={() => setPaused(!paused)}>
        {paused ? <Play size={16} /> : <Pause size={16} />}
      </button>}
    </div>
    <LetterImport onSaved={value => {
      setTemplate(value);
      setIndex(0);
      set({ cover_letters: true });
    }} />
    <div className="letter-preview">
      {!template?.trim() && 'Import a letter to get started.'}
      {template?.trim().split(/\{(company|role|name|why_team)\}/).map((text, i) => {
        if (!(i % 2)) return text;
        if (text === 'name') return String(data.values.legal_name ?? '{Name}');
        const replacement = sample[text as keyof typeof sample];
        return <motion.span key={i} className="letter-slot" layout="size" transition={spring}>
          <AnimatePresence initial={false} mode="popLayout">
            <motion.span key={replacement} initial={{ opacity: 0 }} animate={{ opacity: 1 }}
              exit={{ opacity: 0 }} transition={{ duration: .18 }}>{replacement}</motion.span>
          </AnimatePresence>
        </motion.span>;
      })}
    </div>
    <div className="start-options">
      {[true, false].map(enabled =>
        <button type="button" key={String(enabled)} data-pick className="pill" aria-pressed={enabled === data.values.cover_letters}
          onClick={() => set({ cover_letters: enabled })}>{enabled ? 'Yes, use it' : 'No cover letters'}</button>)}
    </div>
  </>;
}

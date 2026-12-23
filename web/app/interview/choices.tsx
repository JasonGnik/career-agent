import { motion } from 'motion/react';
import { useState } from 'react';
import { Segment, spring } from './animated';
import type { Intake } from './intake-fields';

export type Control = { data: Intake; set: (values: Intake['values']) => void };
const yesNo = { yes: 'Yes', no: 'No' };
const eeo: Record<string, string[]> = {
  eeo_pronouns: ['She/her', 'He/him', 'They/them', 'She/they', 'He/they'],
  eeo_transgender: ['Yes', 'No'],
  eeo_veteran_spouse: ['Yes', 'No'],
  eeo_sexual_orientation: ['Straight', 'Gay', 'Lesbian', 'Bisexual', 'Asexual', 'Pansexual', 'Queer'],
  eeo_education: ['High school', 'Some college', 'Associate', 'Bachelor’s', 'Master’s', 'Doctorate'],
  eeo_gender: ['Female', 'Male', 'Non-binary', 'Another gender'],
  eeo_race: ['American Indian or Alaska Native', 'Asian', 'Black or African American', 'Native Hawaiian or Other Pacific Islander', 'White', 'Two or more races'],
  eeo_ethnicity: ['Hispanic or Latino', 'Not Hispanic or Latino'],
  eeo_hispanic_or_latino: ['Yes', 'No'],
  eeo_veteran: ['Protected veteran', 'Not a protected veteran'],
  eeo_disability: ['Yes, I have or have had a disability', 'No, I have never had a disability'],
};

function Pills({ options, selected, choose, ranked }: {
  options: Record<string, string>; selected: string[]; choose: (id: string) => void; ranked?: boolean;
}) {
  return <div className="tap-options">{Object.entries(options).map(([key, label], i) => {
    const rank = selected.indexOf(key);
    return <motion.button type="button" data-pick key={key} className="pill"
      initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: Math.min(i, 8) * .03 }}
      aria-pressed={rank >= 0} onClick={() => choose(key)}>
      {ranked && rank >= 0 && <motion.b initial={{ scale: .6 }} animate={{ scale: 1 }} transition={spring}>{rank + 1}</motion.b>}
      {label}
    </motion.button>;
  })}</div>;
}

function toggle(list: string[], key: string) {
  return list.includes(key) ? list.filter(item => item !== key) : [...list, key];
}

export function Choice({ data, set, id }: Control & { id: string }) {
  const value = data.values[id];
  const field = data.fields[id];
  if (field.kind === 'boolean') return <Segment options={yesNo}
    value={value == null ? '' : value ? 'yes' : 'no'} onChange={key => set({ [id]: key === 'yes' })} />;
  const options = eeo[id] ? {
    ...Object.fromEntries(eeo[id].map(label => [label, label])),
    ...(typeof value === 'string' && { [value]: value }),
    'Decline to answer': 'Prefer not to say',
  } : field.options;
  const multi = field.kind === 'multi';
  const selected = Array.isArray(value) ? value : value == null ? [] : [String(value)];
  return <>
    {multi && <p>Choose all that apply.</p>}
    {eeo[id] && <p>Voluntary · Tap again to clear. Leave blank to skip.</p>}
    <Pills options={options} selected={selected} choose={key => {
      if (eeo[id] && key === value) return set({ [id]: null });
      const edits: Intake['values'] = { [id]: multi ? toggle(selected, key) : key };
      if (id === 'work_authorization.status') {
        edits.authorized = key === 'no_us_authorization' ? false : key.startsWith('us_') ? true : null;
      }
      set(edits);
    }} />
  </>;
}

export function StandingAnswers({ data, set }: Control) {
  const rules = Object.entries(data.fields).filter(([, field]) => field.group === 'Standing answers');
  return <>
    <p>Choose which answers to reuse across jobs. Leave a rule off to decide for each job.</p>
    {rules.map(([key, field]) => <div className="tap-options" key={key}>
      <button type="button" data-pick className="pill" aria-pressed={Boolean(data.values[key])}
        onClick={() => set({ [key]: !data.values[key] })}>{field.label}</button>
      <small>{field.description}</small>
    </div>)}
  </>;
}

export function Locations({ data, set }: Control) {
  const modes = (data.values.work_modes ?? []) as string[];
  const places = ((data.values['locations.tiers'] ?? []) as string[][]).flat();
  const { remote_us, remote_worldwide, anywhere, ...cities } = data.fields['locations.tiers'].options;
  const [expanded, expand] = useState(false);
  const home = String(data.values.city ?? '').toLowerCase();
  const shown = Object.entries(cities)
    .sort(([, a], [, b]) => Number(b.toLowerCase().startsWith(home)) - Number(a.toLowerCase().startsWith(home)))
    .filter(([key], i) => expanded || i < 5 || places.includes(key));
  return <>
    <p>Choose work arrangements, then tap places in order of preference.</p>
    <Pills options={{ remote: 'Remote', hybrid: 'Hybrid', on_site: 'On-site' }} selected={modes} choose={mode => {
      const next = toggle(modes, mode);
      const keep = places.filter(place => place.startsWith('remote_') ? next.includes('remote') : next.some(m => m !== 'remote'));
      if (mode === 'remote' && next.includes(mode)) keep.push('remote_us');
      set({ work_modes: next, 'locations.tiers': keep.map(p => [p]) });
    }} />
    <Pills ranked options={{ anywhere, remote_us, remote_worldwide, ...Object.fromEntries(shown) }} selected={places}
      choose={place => {
        const next = toggle(places, place);
        const remote = next.some(p => p.startsWith('remote_'));
        const local = modes.filter(m => m !== 'remote');
        if (next.some(p => !p.startsWith('remote_')) && !local.length) local.push('hybrid', 'on_site');
        set({ 'locations.tiers': next.map(p => [p]), work_modes: remote ? [...local, 'remote'] : local,
          ...(place === 'anywhere' && next.includes(place) && { willing_to_relocate: true }) });
      }} />
    <button className="text-action" aria-expanded={expanded} onClick={() => expand(!expanded)}>
      {expanded ? 'Fewer cities' : 'All cities'}
    </button>
  </>;
}

export function Quote({ data, set }: Control) {
  const floor = Number(data.values['pay.minimum_annual_usd']);
  const amount = Number(data.values.salary_expectation);
  const options = Object.fromEntries([...new Set([floor, floor + 10000, floor + 25000, amount].filter(Boolean))]
    .map(n => [n, '$' + n.toLocaleString('en-US')]));
  const [custom, showCustom] = useState(false);
  return <>
    <p>Your search minimum stays private unless you choose it here.</p>
    <Pills options={{ ...options, custom: 'Another amount', depends: 'Decide per job' }}
      selected={[custom ? 'custom' : data.values.salary_depends ? 'depends' : String(amount)]}
      choose={key => {
        showCustom(key === 'custom');
        set({ salary_depends: key === 'depends', salary_expectation: key === 'depends' ? null : key === 'custom' ? amount || floor : Number(key) });
      }} />
    {custom && <label>Annual USD<input autoFocus type="number" min="0" value={String(data.values.salary_expectation ?? '')}
      onChange={e => set({ salary_expectation: e.target.value ? Number(e.target.value) : null })} /></label>}
  </>;
}

const autocomplete: Record<string,string> = {
  legal_name: 'name', phone: 'tel', email: 'email', street_address: 'street-address',
  city: 'address-level2', state: 'address-level1', country: 'country-name', postal_code: 'postal-code',
};

export function Inputs({ data, set, ids }: Control & { ids: string[] }) {
  return <>
    {ids.includes('phone_country') && <button className="pill quick" data-pick
      onClick={() => set({ phone_country: 'United States', phone_country_code: '+1' })}>Use US number (+1)</button>}
    {ids.includes('country') && <button className="pill quick" data-pick
      onClick={() => set({ country: 'United States', work_countries: 'United States' })}>I live and work in the US</button>}
    <div className="tap-grid">{ids.map(id => {
      const field = data.fields[id];
      const type = field.kind === 'number' ? 'number' : id === 'phone' ? 'tel' : id === 'email' ? 'email' : id === 'date_of_birth' ? 'date' : 'text';
      return <label key={id}>{field.label}
        <input type={type} autoComplete={autocomplete[id]} value={String(data.values[id] ?? '')}
          min={field.min} max={field.max} step={field.step} onChange={event => {
            const value = event.target.value;
            set({ [id]: type === 'number' && value ? Number(value) : value });
          }} />
      </label>;
    })}</div>
  </>;
}

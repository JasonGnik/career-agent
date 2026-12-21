import { useState } from 'react';
import { LocationSearch } from './location-search';
import { movePlace, placeName } from './locations';
import type { FinderCriteria, FinderRules, RuleCatalog, RuleOption } from '../types';
import { AddChoice, Chip, Group, RemovableChip } from './criteria-controls';
import { toggle } from './selections';

type Controls = {rules: FinderRules; catalog: RuleCatalog; update: (changes: Partial<FinderRules>) => void};

function Select({label, options, value, empty, onChange}: {
  label: string; options: readonly RuleOption[]; value: string; empty?: string; onChange: (value: string) => void;
}) {
  return <label className="finder-inline">{label}
    <select value={value} onChange={e => onChange(e.target.value)}>
      {empty && <option value="">{empty}</option>}
      {options.map(o => <option key={o.const} value={o.const} title={o.description}>{o.title}</option>)}
    </select>
  </label>;
}

function Chips({label, options, values, onChange}: {
  label: string; options: RuleOption[]; values: string[]; onChange: (values: string[]) => void;
}) {
  return <Group label={label}>{options.map(o => <Chip key={o.const} label={o.title} pressed={values.includes(o.const)}
    disabled={values.length === 1 && values.includes(o.const)}
    onClick={() => onChange(toggle(values, o.const))} />)}</Group>;
}

function nameFor(options: RuleOption[], key: string) {
  return options.find(o => o.const === key)?.title ?? key;
}

function MoveUp<T>({label, items, index, onMove}: {
  label: string; items: T[]; index: number; onMove: (items: T[]) => void;
}) {
  if (!index) return null;
  return <button type="button" aria-label={'Move up ' + label} onClick={() => {
    const next = [...items];
    [next[index - 1], next[index]] = [items[index], items[index - 1]];
    onMove(next);
  }}>↑</button>;
}

function Locations({rules: {locations: {tiers}, work_modes}, catalog, update}: Controls) {
  const [target, setTarget] = useState(0);
  const places = catalog.place.oneOf;
  const selected = tiers.flat();
  const options = tiers.map((_, i) => <option key={i} value={i}>Tier {i + 1}</option>);
  const newTier = <option value={tiers.length}>{tiers.length ? 'New tier' : 'Tier 1'}</option>;
  function change(place: string, destination?: number) {
    const next = movePlace(tiers, place, destination);
    setTarget(Math.min(target, Math.max(0, next.length - 1)));
    update({locations: {tiers: next}});
  }
  return <Group label="Locations">
    <small>Tier 1 ranks highest. Add places to the same tier to rank them equally.</small>
    <LocationSearch places={places} selected={selected} onAdd={place => change(place, target)}>
      <label className="finder-inline">to
        <select aria-label="Add location to" value={target} onChange={e => setTarget(Number(e.target.value))}>
          {options}{newTier}
        </select>
      </label>
    </LocationSearch>
    {tiers.map((tier, i) => <div className="finder-rule-row finder-tier" key={i} role="group" aria-label={'Tier ' + (i + 1)}>
      <span>Tier {i + 1}</span>
      <MoveUp label={'tier ' + (i + 1)} items={tiers} index={i} onMove={tiers => update({locations: {tiers}})} />
      {tier.map(place => {
        const name = placeName(places, place);
        return <span className="finder-removable" data-selected key={place}>
          <span className="finder-chip-label">{name}</span>
          {selected.length > 1 && <select aria-label={'Move ' + name} value="" onChange={e => change(place, Number(e.target.value))}>
            <option value="" disabled>Move</option>
            {options.filter((_, j) => j !== i)}
            {(tier.length > 1 || i < tiers.length - 1) && newTier}
          </select>}
          <button className="finder-chip-remove" type="button" aria-label={'Remove ' + name} onClick={() => change(place)}>×</button>
        </span>;
      })}
    </div>)}
    {selected.some(p => p.startsWith('remote_')) && !work_modes.includes('remote') &&
      <small role="status">Remote jobs are excluded. Select Remote under Workplace to include them.</small>}
    {selected.some(p => !p.startsWith('remote_')) && !work_modes.some(mode => mode !== 'remote') &&
      <small role="status">City searches are off. Select Hybrid or On-site under Workplace to include them.</small>}
  </Group>;
}

const stances = [{const: 'wanted', title: 'Wanted'}, {const: 'nearby', title: 'Nearby'}, {const: 'excluded', title: 'Excluded'}] as const;

type FamilyControls = Controls & {
  mode: FinderCriteria['family_mode'];
  onMode: (mode: FinderCriteria['family_mode']) => void;
};

function Families({rules, catalog, update, mode, onMode}: FamilyControls) {
  const {families} = rules;
  return <Group label="Job families">
    <small>Job families group similar work so Finder can rank wanted jobs above nearby ones.</small>
    <dl className="finder-summary" aria-live="polite">
      {stances.map(({const: key, title}) => families[key].length > 0 && <div key={key}>
        <dt>{title}</dt><dd>{families[key].map(f => nameFor(catalog.job_family.oneOf, f)).join(' · ')}</dd>
      </div>)}
    </dl>
    <details className="finder-preview">
      <summary>Advanced · {mode === 'auto' ? 'Families follow your roles' : 'Manual families'}</summary>
      <label className="finder-inline"><input type="checkbox" checked={mode === 'manual'}
        onChange={e => onMode(e.target.checked ? 'manual' : 'auto')} /> Set families manually</label>
      {mode === 'manual' && <ManualFamilies rules={rules} catalog={catalog} update={update} />}
    </details>
  </Group>;
}

function ManualFamilies({rules: {families, levels}, catalog, update}: Controls) {
  const selected = new Set([...families.wanted, ...families.nearby, ...families.excluded,
    ...levels.family_limits.map(limit => limit.family)]);
  const available = catalog.job_family.oneOf.filter(o => !selected.has(o.const));
  function limits(family: string, max_level: string) {
    const other = levels.family_limits.filter(row => row.family !== family);
    return {...levels, family_limits: max_level ? [...other, {family, max_level}] : other};
  }
  function move(family: string, stance: string) {
    const set = (key: 'wanted' | 'nearby' | 'excluded') => stance === key
      ? [...families[key], family] : families[key].filter(item => item !== family);
    update({families: {...families, wanted: set('wanted'), nearby: set('nearby'), excluded: set('excluded')},
      levels: stance === 'excluded' || !stance ? limits(family, '') : levels});
  }
  return <>
    {catalog.job_family.oneOf.filter(o => selected.has(o.const)).map(({const: family, title: name}) => {
      const stance = families.wanted.includes(family) ? 'wanted' : families.nearby.includes(family) ? 'nearby'
        : families.excluded.includes(family) ? 'excluded' : '';
      return <div className="finder-rule-row" key={family} role="group" aria-label={name} data-stance={stance}>
        <RemovableChip label={name} onRemove={() => move(family, '')} />
        <Select label="Match" options={stances} value={stance} empty={stance ? undefined : 'Unlisted'}
          onChange={value => move(family, value)} />
        {stance !== 'excluded' && <Select label="Up to" options={catalog.level.oneOf} empty="Any level"
          value={levels.family_limits.find(row => row.family === family)?.max_level ?? ''}
          onChange={level => update({levels: limits(family, level)})} />}
      </div>;
    })}
    {available.length > 0 && <>
      <Select label="Add family" options={available} value="" empty="Choose family"
        onChange={family => move(family, 'wanted')} />
      <Select label="Exclude family" options={available} value="" empty="Optional"
        onChange={family => move(family, 'excluded')} />
    </>}
    <small>Excluded families are filtered out. Turn off manual settings to rebuild wanted and nearby families from your roles.</small>
  </>;
}

function Ranking({rules, catalog, update}: Controls) {
  const {order} = rules.ranking;
  const keys = catalog.rank_key.oneOf;
  const available = keys.filter(o => !order.includes(o.const));
  return <Group label="Ranking">
    <small>Finder ranks by fit and feedback. Jobs posted in the past 7 days get 20 extra ranking points. These choices break ties in order.</small>
    {rules.years && <small>Experience breaks ties {order.length > 1 && order.at(-1) === 'newer_posting'
      ? 'before Newer first' : 'after these choices'}. Jobs within your experience come first, then jobs
      with no stated years, then stretches.</small>}
    {order.map((key, i) => {
      const name = nameFor(keys, key);
      return <div key={key} className="finder-rule-row">
        <span>{i + 1}. {name}</span>
        <MoveUp label={name} items={order} index={i} onMove={order => update({ranking: {order}})} />
        {order.length > 1 && <button type="button" aria-label={'Remove ' + name}
          onClick={() => update({ranking: {order: toggle(order, key)}})}>×</button>}
      </div>;
    })}
    {available.length > 0 && <Select label="Add tie-breaker" options={available} empty="Choose priority" value=""
      onChange={key => update({ranking: {order: [...order, key]}})} />}
  </Group>;
}

const halfYears = (max: number) => Array.from({length: 2 * max + 1}, (_, i) => ({const: String(i / 2), title: String(i / 2)}));
const pay = Array.from({length: 101}, (_, i) => ({const: String(i * 5000), title: i ? '$' + i * 5 + ',000' : 'No minimum'}));

export function RuleControls(props: FamilyControls) {
  const {rules, catalog, update} = props;
  const {levels, years, travel, work_authorization: auth, clearance, degree, excluded_companies: companies} = rules;
  const minimum = rules.pay.minimum_annual_usd;
  const payOptions = minimum % 5000 === 0 ? pay : [...pay, {const: String(minimum), title: '$' + minimum.toLocaleString('en-US')}];
  const buckets = catalog.travel_bucket.oneOf;
  const index = (key: string) => buckets.findIndex(o => o.const === key);
  const exclude = (company: string) => update({excluded_companies: toggle(companies, company)});
  return <>
    <Families {...props} />
    <Locations {...props} />
    <Chips label="Workplace" options={catalog.mode.oneOf} values={rules.work_modes} onChange={work_modes => update({work_modes})} />
    <Group label="Pay and age">
      <Select label="Minimum annual USD" options={payOptions} value={String(minimum)}
        onChange={value => update({pay: {minimum_annual_usd: Number(value)}})} />
      <Select label="Posted within" options={catalog.posted_window.oneOf} value={rules.posting_age}
        onChange={posting_age => update({posting_age})} />
    </Group>
    <details className="finder-more">
      <summary>Experience and travel<span>{years ? 'Up to ' + (years.experience + years.stretch) + ' years' : 'Any experience'} · {nameFor(buckets, travel.cut_above)} max</span></summary>
      <Group label="Experience">
        <Select label="Years of experience" options={halfYears(40)} value={String(years?.experience ?? '')} empty="Any"
          onChange={value => update({years: value ? {stretch: 2, read_range_as: 'low_end', ...years, experience: Number(value)} : null})} />
        {years && <>
          <Select label="Years above my experience" options={halfYears(10)} value={String(years.stretch)}
            onChange={value => update({years: {...years, stretch: Number(value)}})} />
          <small>Include jobs asking for up to {years.experience + years.stretch} years of experience.</small>
          <Select label="Years range" options={catalog.range_reading.oneOf} value={years.read_range_as}
            onChange={read_range_as => update({years: {...years, read_range_as}})} />
        </>}
      </Group>
      <Chips label="Site levels" options={catalog.level.oneOf} values={levels.keep}
        onChange={keep => update({levels: {...levels, keep}})} />
      <Group label="Travel">
        <Select label="Maximum travel" options={buckets} value={travel.cut_above}
          onChange={cut_above => update({travel: {...travel, cut_above,
            rank_lower_above: index(travel.rank_lower_above) > index(cut_above) ? cut_above : travel.rank_lower_above}})} />
        <Select label="Rank lower above" options={buckets.slice(0, index(travel.cut_above) + 1)} value={travel.rank_lower_above}
          onChange={rank_lower_above => update({travel: {...travel, rank_lower_above}})} />
        <p>Travel ranges use the low end. A range of 25–50% counts as 25%.</p>
      </Group>
    </details>
    <details className="finder-more">
      <summary>Employment and qualifications</summary>
      <Chips label="Employment" options={catalog.employment_type.oneOf} values={rules.employment_types}
        onChange={employment_types => update({employment_types})} />
      <Group label="Authorization">
        <Select label="US work status" options={catalog.authorization_status.oneOf} empty="Unspecified" value={auth?.status ?? ''}
          onChange={status => update({work_authorization: status ? {status, needs_sponsorship: auth?.needs_sponsorship ?? false} : null})} />
        {auth && <Chip label="I need sponsorship" pressed={auth.needs_sponsorship}
          onClick={() => update({work_authorization: {...auth, needs_sponsorship: !auth.needs_sponsorship}})} />}
      </Group>
      <Group label="Clearance">
        <Select label="Active clearance" options={catalog.clearance_level.oneOf} empty="Unspecified" value={clearance?.held ?? ''}
          onChange={held => update({clearance: held ? {held, will_obtain: clearance?.will_obtain ?? true} : null})} />
        {clearance && <Chip label="Willing to obtain clearance" pressed={clearance.will_obtain}
          onClick={() => update({clearance: {...clearance, will_obtain: !clearance.will_obtain}})} />}
      </Group>
      <Group label="Education">
        <Select label="Highest degree" options={catalog.degree_level.oneOf} empty="Unspecified" value={degree?.held ?? ''}
          onChange={held => update({degree: held ? {held, equivalent_experience_ok: degree?.equivalent_experience_ok ?? true} : null})} />
        {degree && <Chip label="Accept equivalent experience" pressed={degree.equivalent_experience_ok}
          onClick={() => update({degree: {...degree, equivalent_experience_ok: !degree.equivalent_experience_ok}})} />}
      </Group>
    </details>
    <details className="finder-more">
      <summary>Ranking and history<span>{nameFor(catalog.rank_key.oneOf, rules.ranking.order[0])}</span></summary>
      <Ranking {...props} />
      <p>Finder skips jobs you declined or applied to. Other jobs show how often you’ve applied to that company.</p>
      <Group label="Exclusions">
        {companies.map(company => <RemovableChip key={company} label={company} onRemove={() => exclude(company)} />)}
        {companies.length < 50 && <AddChoice noun="company" choices={[]} selected={companies} maxLength={80} onAdd={exclude} />}
      </Group>
    </details>
  </>;
}

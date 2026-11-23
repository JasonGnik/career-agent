import { useState, type ReactNode } from 'react';
import type { FinderCriteria, FinderOptions, FinderProfile, FinderStatus } from '../types';
import { AddChoice, Chip, Range } from './criteria-controls';
import { ProfileSection } from './profile-section';
import { selectionWarning, toggle } from './selections';

function Group({label, children}: {label: string; children: ReactNode}) {
  return <fieldset className="finder-group"><legend className="rv-kicker">{label}</legend>
    <div className="rv-pills finder-choices">{children}</div></fieldset>;
}

const advanced = {
  per_branch_search_budget: 'Searches per branch', backlog_cap: 'Backlog cap',
  recency_bonus: 'Recency bonus points', tavily_credit_usd: 'USD per search credit',
} as const;

export function CriteriaForm({criteria, options, status, profile, busy, onFind, onImport, error}: {
  criteria: FinderCriteria; options: FinderOptions; status: FinderStatus; profile: FinderProfile; busy: boolean;
  onFind: (criteria: FinderCriteria) => void; onImport: () => Promise<void>; error: string;
}) {
  const [s, set] = useState(criteria);
  const [uploading, setUploading] = useState(false);
  const warning = selectionWarning(s, !!profile.facts.length) || status.message;
  const disabled = busy || uploading || !!warning || !status.ready;
  function update<K extends keyof FinderCriteria>(key: K, value: FinderCriteria[K]) {
    set(prev => ({...prev, [key]: value}));
  }
  type List = 'role_categories' | 'custom_roles' | 'cities' | 'workplace' | 'experience_levels' | 'preferences' | 'routes';
  function chips(key: List, values: string[], labels?: Record<string, string>) {
    return values.map(v => <Chip key={v} label={labels?.[v] ?? v} pressed={s[key].includes(v)}
      onClick={() => update(key, toggle(s[key], v))} />);
  }
  const roleNames = Object.keys(options.roles);
  const covered = [...s.custom_roles, ...s.role_categories.flatMap(r => [r, ...options.roles[r]])];
  const regionValue = JSON.stringify(s.remote_regions);
  const regionOptions = Object.entries(options.remote_regions);
  return <article className="rv-card finder-form"><p className="rv-kicker">Finder</p><h1>Search criteria</h1>
    <ProfileSection profile={profile} live={status.live_enabled} busy={busy || uploading} onBusy={setUploading} onImport={onImport} />
    <form onSubmit={e => {e.preventDefault(); if (!disabled) onFind(s);}}>
      <fieldset disabled={busy} className="finder-controls">
        <Group label="Roles">{chips('role_categories', roleNames)}{chips('custom_roles', s.custom_roles)}
          <AddChoice noun="role" choices={[...roleNames, ...Object.values(options.roles).flat()]} selected={covered}
            onAdd={v => roleNames.includes(v) ? update('role_categories', [...s.role_categories, v]) : update('custom_roles', [...s.custom_roles, v])} />
        </Group>
        <Group label="Location">{chips('cities', s.cities)}
          <AddChoice noun="city" choices={options.cities} selected={s.cities} onAdd={v => update('cities', [...s.cities, v])} />
        </Group>
        <Group label="Workplace"><div className="finder-segmented">{chips('workplace', options.workplace)}</div>
          {s.workplace.includes('Remote') && <label className="finder-inline">Remote region
            <select value={regionValue} onChange={e => update('remote_regions', JSON.parse(e.target.value))}>
              {regionOptions.map(([name, regions]) => <option key={name} value={JSON.stringify(regions)}>{name}</option>)}
              {!regionOptions.some(([,r]) => JSON.stringify(r) === regionValue) && <option value={regionValue}>{s.remote_regions.join(' & ')}</option>}
            </select></label>}
        </Group>
        <Group label="Experience level"><div className="finder-segmented">{chips('experience_levels', options.experience_levels)}</div></Group>
        <div className="finder-limits">
          <Range label="Minimum base salary" value={s.salary_min} min={0} max={300000} step={10000}
            display={s.salary_min ? '$' + (s.salary_min / 1000) + 'k+' : 'No minimum'} onChange={v => update('salary_min', v)} />
          <Range label="Number of jobs" value={s.target_count} min={5} max={50} step={1} display={String(s.target_count)}
            onChange={v => update('target_count', v)} />
        </div>
        <div className="finder-limits"><label className="finder-select"><span className="rv-kicker">Posted within</span>
          <select value={s.posted_within_days ?? ''} onChange={e => update('posted_within_days', e.target.value ? Number(e.target.value) : null)}>
            {Object.entries(options.posted_within).map(([label, days]) => <option key={label} value={days ?? ''}>{label}</option>)}
            {!Object.values(options.posted_within).includes(s.posted_within_days) &&
              <option value={s.posted_within_days ?? ''}>Past {s.posted_within_days} days</option>}
          </select></label>
          <Group label="Sources">{chips('routes', Object.keys(options.routes), options.routes)}</Group>
        </div>
        <Group label="Preferences">{chips('preferences', options.preferences)}</Group>
        <details className="finder-details"><summary>Advanced</summary>
          <div className="finder-advanced">{(Object.keys(advanced) as (keyof typeof advanced)[]).map(key =>
            <label key={key}>{advanced[key]}<input type="number" name={key} defaultValue={s[key]} required
              min={key === 'backlog_cap' ? 1 : key === 'tavily_credit_usd' ? 0.000001 : 0}
              step={key === 'tavily_credit_usd' || key === 'recency_bonus' ? 'any' : 1}
              onChange={e => update(key, e.target.valueAsNumber)} /></label>)}
            <label className="finder-note">Anything else?<input type="text" value={s.note} maxLength={Math.max(4000, criteria.note.length)}
              onChange={e => update('note', e.target.value)} /></label>
          </div></details>
      </fieldset>
      {(error || warning) && <p role="alert" className="rv-message">{error || warning}</p>}
      <div className="rv-actions finder-submit"><button className="rv-approve" type="submit" disabled={disabled}>Find jobs</button></div>
      <p className="finder-muted finder-cap">Spend cap ${status.run_cap_usd} per run</p>
    </form></article>;
}

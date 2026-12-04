import { useRef, useState, type ReactNode } from 'react';
import type { FinderCriteria, FinderOptions, FinderProfile, FinderStatus } from '../types';
import { api } from '../api';
import { AddChoice, Chip, Range, RemovableChip } from './criteria-controls';
import { ProfileSection } from './profile-section';
import { addRole, removeRole, resetRoles, selectionWarning, toggle } from './selections';

function Group({label, children}: {label: string; children: ReactNode}) {
  return <fieldset className="finder-group"><legend className="rv-kicker">{label}</legend>
    <div className="rv-pills finder-choices">{children}</div></fieldset>;
}

export function CriteriaForm({criteria, options, status, profile, busy, onFind, onImport, onStatus, error, applicationSearch}: {
  criteria: FinderCriteria; options: FinderOptions; status: FinderStatus; profile: FinderProfile; busy: boolean;
  onFind: (criteria: FinderCriteria) => void; onImport: () => Promise<void>; onStatus: (status: FinderStatus) => void; error: string;
  applicationSearch?: boolean;
}) {
  const [s, set] = useState(criteria);
  const [uploading, setUploading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState('');
  const writePending = useRef(false);
  async function persist(next: FinderCriteria, refreshStatus = false) {
    if (writePending.current) return;
    writePending.current = true;
    setSaving(true); setSaveError('');
    try {
      const saved = await api<FinderCriteria>('/finder/criteria', {method: 'PUT', body: JSON.stringify(next)});
      set(saved);
      if (refreshStatus) onStatus(await api<FinderStatus>('/finder/status'));
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : 'Could not save your changes.');
    } finally { writePending.current = false; setSaving(false); }
  }
  const warning = selectionWarning(s, !!profile.facts.length) || status.message;
  const disabled = busy || saving || uploading || !!warning || !status.ready;
  function update<K extends keyof FinderCriteria>(key: K, value: FinderCriteria[K]) {
    set(prev => ({...prev, [key]: value}));
  }
  type List = 'workplace' | 'experience_levels' | 'routes';
  function chips(key: List, values: string[], labels?: Record<string, string>) {
    return values.map(v => <Chip key={v} label={labels?.[v] ?? v} pressed={s[key].includes(v)}
      onClick={() => {
        const selected = toggle(s[key], v);
        if (key === 'routes') void persist({...s, routes: selected}, true);
        else update(key, selected);
      }} />);
  }
  const roleNames = Object.keys(options.roles);
  const regionValue = JSON.stringify(s.remote_regions);
  const regionOptions = Object.entries(options.remote_regions);
  return <article className="rv-card finder-form"><p className="rv-kicker">Finder</p><h1>Search criteria</h1>
    <ProfileSection profile={profile} live={status.live_enabled} busy={busy || uploading} onBusy={setUploading} onImport={onImport} />
    <form onSubmit={e => {e.preventDefault(); if (!disabled) onFind(s);}}>
      <fieldset disabled={busy || saving} className="finder-controls" aria-busy={saving}>
        <Group label="Roles">{s.role_list.map(role => {
          const key = roleNames.includes(role) ? 'role_categories' : 'custom_roles';
          return <RemovableChip key={role} label={role} pressed={s[key].includes(role)}
            onToggle={() => persist({...s, [key]: toggle(s[key], role)})} onRemove={() => persist(removeRole(s, role))} />;
        })}
          <AddChoice noun="role" choices={[...roleNames, ...Object.values(options.roles).flat()]} selected={s.role_list}
            onAdd={v => persist(addRole(s, v, roleNames))} />
          <button type="button" className="finder-reset" onClick={() => persist(resetRoles(s, roleNames))}>Reset roles</button>
        </Group>
        <Group label="Location">{s.cities.map(city => <RemovableChip key={city} label={city}
          onRemove={() => persist({...s, cities: s.cities.filter(name => name !== city)})} />)}
          <AddChoice noun="city" choices={options.cities} selected={s.cities} onAdd={v => persist({...s, cities: [...s.cities, v]})} />
        </Group>
        <Group label="Workplace"><div className="finder-segmented">{chips('workplace', options.workplace)}</div>
          {s.workplace.includes('Remote') && <label className="finder-inline">Remote region
            <select value={regionValue} onChange={e => update('remote_regions', JSON.parse(e.target.value))}>
              {regionOptions.map(([name, regions]) => <option key={name} value={JSON.stringify(regions)}>{name}</option>)}
              {!regionOptions.some(([,r]) => JSON.stringify(r) === regionValue) && <option value={regionValue}>{s.remote_regions.join(' & ')}</option>}
            </select></label>}
        </Group>
        <Group label="Experience level"><div className="finder-segmented">{chips('experience_levels', options.experience_levels)}</div></Group>
        <label className="finder-inline"><input type="checkbox" checked={s.auto_apply_only ?? true}
          onChange={e => void persist({...s, auto_apply_only:e.target.checked})} /> Only jobs on supported application boards</label>
        <label className="finder-inline"><input type="checkbox" checked={s.prefer_startups}
          onChange={e => update('prefer_startups', e.target.checked)} /> Prefer startups</label>
        <div className="finder-limits">
          <Range label="Minimum base salary" value={s.salary_min} min={0} max={300000} step={10000}
            display={s.salary_min ? '$' + (s.salary_min / 1000) + 'k+' : 'No minimum'} onChange={v => update('salary_min', v)} />
          <Range label="Number of jobs" value={s.target_count} min={5} max={100} step={1} display={String(s.target_count)}
            onChange={v => update('target_count', v)} />
        </div>
        <div className="finder-limits"><label className="finder-select"><span className="rv-kicker">Posted within</span>
          <select value={s.posted_within_days ?? ''} onChange={e => update('posted_within_days', e.target.value ? Number(e.target.value) : null)}>
            {Object.entries(options.posted_within).map(([label, days]) => <option key={label} value={days ?? ''}>{label}</option>)}
            {!Object.values(options.posted_within).includes(s.posted_within_days) &&
              <option value={s.posted_within_days ?? ''}>Past {s.posted_within_days} days</option>}
          </select></label>
        <label className="finder-inline">Prefer postings from
          <select value={s.preferred_posting_days ?? ''} onChange={e => update('preferred_posting_days', e.target.value ? Number(e.target.value) : null)}>
            <option value="">No preference</option>
            {[3, 7, 14, 30, ...(s.preferred_posting_days && ![3, 7, 14, 30].includes(s.preferred_posting_days) ? [s.preferred_posting_days] : [])]
              .map(days => <option key={days} value={days}>Past {days} days</option>)}
          </select>
        </label>
          <Group label="Sources">{chips('routes', Object.keys(options.routes), options.routes)}</Group>
        </div>
      </fieldset>
      {(saveError || error || warning) && <p role="alert" className="rv-message">{saveError || error || warning}</p>}
      <div className="rv-actions finder-submit">
        {applicationSearch && <button type="button" className="rv-skip" disabled={busy || saving || uploading}
          onClick={() => void persist(s)}>Save criteria</button>}
        <button className="rv-approve" type="submit" disabled={disabled}>{applicationSearch ? 'Find new jobs' : 'Find jobs'}</button>
      </div>
      <p className="finder-muted finder-cap">Spend cap ${status.run_cap_usd} per run</p>
    </form></article>;
}

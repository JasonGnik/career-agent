import { useRef, useState, type ReactNode } from 'react';
import type { FinderCriteria, FinderOptions, FinderProfile, FinderStatus } from '../types';
import { api } from '../api';
import { AddChoice, Chip, Range, RemovableChip } from './criteria-controls';
import { ProfileSection } from './profile-section';
import { addRole, removeRole, resetRoles, selectionWarning, toggle } from './selections';

function Group({label, children}: {label: string; children: ReactNode}) {
  return <div role="group" aria-label={label} className="finder-group">
    <span className="rv-kicker">{label}</span>
    <div className="rv-pills finder-choices">{children}</div></div>;
}

type SavedSelections = FinderCriteria & {individual_contributor_only?: boolean};

function currentSelections({target_count, individual_contributor_only, ...values}: SavedSelections): FinderCriteria {
  return {experience_years: null, years_tolerance: 2, employment_types: [], open_to_relocation: false, ...values};
}

const payOptions = [0, 75000, 100000, 125000, 150000];
const payLabel = (amount: number) => amount ? '$' + (amount / 1000) + 'k+' : 'No minimum';

export function CriteriaForm({criteria, options, status, profile, busy, onFind, onImport, onStatus, error, children}: {
  criteria: FinderCriteria; options: FinderOptions; status: FinderStatus; profile: FinderProfile; busy: boolean;
  onFind: (criteria: FinderCriteria) => void; onImport: () => Promise<void>; onStatus: (status: FinderStatus) => void; error: string;
  children?: ReactNode;
}) {
  const [s, set] = useState(() => currentSelections(criteria));
  const [uploading, setUploading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [allRoles, setAllRoles] = useState(false);
  const [showSetup] = useState(!profile.facts.length);
  const [customPay, setCustomPay] = useState(false);
  const amounts = [...new Set([...payOptions, s.salary_min])].sort((a, b) => a - b);
  const writePending = useRef(false);
  async function persist(next: FinderCriteria, refreshStatus = false) {
    if (writePending.current) return;
    writePending.current = true;
    setSaving(true); setSaved(false); setSaveError('');
    try {
      const current = await api<FinderCriteria>('/finder/criteria', {method: 'PUT', body: JSON.stringify(next)});
      set(currentSelections(current)); setSaved(true);
      if (refreshStatus) onStatus(await api<FinderStatus>('/finder/status'));
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : 'Could not save your changes.');
    } finally { writePending.current = false; setSaving(false); }
  }
  const warning = selectionWarning(s, !!profile.facts.length) || status.message;
  const disabled = busy || saving || uploading || !!warning || !status.ready;
  function update<K extends keyof FinderCriteria>(key: K, value: FinderCriteria[K]) {
    setSaved(false);
    set(prev => ({...prev, [key]: value}));
  }
  function chips(key: 'workplace' | 'experience_levels' | 'employment_types' | 'routes', values: string[], labels?: Record<string, string>) {
    const selected = s[key] ?? [];
    return values.map(v => <Chip key={v} label={labels?.[v] ?? v} pressed={selected.includes(v)}
      onClick={() => persist({...s, [key]: toggle(selected, v)}, key === 'routes')} />);
  }
  function choices(key: 'cities' | 'excluded_title_terms' | 'excluded_companies' | 'preferred_companies', noun: string, hints: string[] = []) {
    const values = s[key] ?? [];
    function change(value: string) {
      const next = {...s, [key]: toggle(values, value)};
      if (key === 'preferred_companies' || key === 'excluded_companies') {
        const opposite = key === 'preferred_companies' ? 'excluded_companies' : 'preferred_companies';
        next[opposite] = s[opposite]?.filter(name => name.toLowerCase() !== value.toLowerCase());
      }
      return persist(next);
    }
    return <>{values.map(value => <RemovableChip key={value} label={value} onRemove={() => change(value)} />)}
      <AddChoice noun={noun} choices={hints} selected={values} onAdd={change} /></>;
  }
  const roleNames = Object.keys(options.roles);
  const selected = [...s.role_categories, ...s.custom_roles];
  const compact = !allRoles && s.role_list.length > 5;
  const shown = compact ? (selected.length ? selected : s.role_list).slice(0, 3) : s.role_list;
  const regionValue = JSON.stringify(s.remote_regions);
  const regionOptions = Object.entries(options.remote_regions);
  const profileSection = <details className="finder-more" open={showSetup}>
    <summary>Résumé and profile<span>{profile.facts.length} saved {profile.facts.length === 1 ? 'fact' : 'facts'}</span></summary>
    <ProfileSection profile={profile} live={status.live_enabled} busy={busy || uploading} onBusy={setUploading} onImport={onImport} />
  </details>;
  return <article className="rv-card finder-form">
    <header><h1>Search criteria</h1>
      <span role="status">{saving ? 'Saving…' : saved ? 'Saved ✓' : selected.length + (selected.length === 1 ? ' role' : ' roles')}</span>
    </header>
    {children}
    <form onSubmit={e => {e.preventDefault(); if (!disabled) onFind(s);}}>
      <fieldset disabled={busy || saving} className="finder-controls" aria-busy={saving}>
        <Group label="Target roles">{shown.map(role => {
          const key = roleNames.includes(role) ? 'role_categories' : 'custom_roles';
          return <RemovableChip key={role} label={role} pressed={s[key].includes(role)}
            onToggle={() => persist({...s, [key]: toggle(s[key], role)})} onRemove={() => persist(removeRole(s, role))} />;
        })}
          {s.role_list.length > 5 && <button type="button" aria-expanded={allRoles} onClick={() => setAllRoles(!allRoles)}>
            {allRoles ? 'Show less' : selected.length > shown.length ? '+' + (selected.length - shown.length) + ' more' : 'All roles'}</button>}
          <AddChoice noun="role" choices={[...s.role_list, ...roleNames, ...Object.values(options.roles).flat()]} selected={selected}
            onAdd={v => persist(addRole(s, v, roleNames))} />
          {!compact && <button type="button" className="finder-reset" onClick={() => persist(resetRoles(s, roleNames))}>Reset roles</button>}
        </Group>
        <Group label="Locations">{choices('cities', 'city', options.cities)}
          <label className="finder-inline"><input type="checkbox" checked={s.open_to_relocation}
            onChange={e => void persist({...s, open_to_relocation: e.target.checked})} /> Open to relocation</label>
        </Group>
        <Group label="Workplace">{chips('workplace', options.workplace)}
          {s.workplace.includes('Remote') && <label className="finder-inline">Remote region
            <select value={regionValue} onChange={e => persist({...s, remote_regions: JSON.parse(e.target.value)})}>
              {regionOptions.map(([name, regions]) => <option key={name} value={JSON.stringify(regions)}>{name}</option>)}
              {!regionOptions.some(([,r]) => JSON.stringify(r) === regionValue) && <option value={regionValue}>{s.remote_regions.join(' & ')}</option>}
            </select></label>}
        </Group>
        <Group label="Employment types">
          {chips('employment_types', options.employment_types ?? ['Full-time', 'Part-time', 'Contract', 'Internship', 'Temporary'])}
          {!s.employment_types?.length && <small className="finder-muted">All types included</small>}
        </Group>
        <Group label="Experience">
          <label className="finder-inline">Years of experience
            <input type="number" min={0} step={1} placeholder="Any" value={s.experience_years ?? ''}
              onChange={e => {
                if (e.target.validity.valid) update('experience_years', e.target.value === '' ? null : e.target.valueAsNumber);
              }} /></label>
          <label className="finder-inline">Extra years allowed
            <input type="number" min={0} step={1} placeholder="2" value={s.years_tolerance ?? ''}
              onChange={e => {
                if (e.target.validity.valid) update('years_tolerance', e.target.value === '' ? undefined : e.target.valueAsNumber);
              }} /></label>
        </Group>
        <Group label="Required responsibilities">
          {([['direct_reports', 'Manage direct reports'], ['daily_operations', 'Run daily operations'],
            ['revenue_target', 'Own a revenue target']] as const).map(([key, label]) => {
            const selected = s.required_duties ?? [];
            return <Chip key={key} label={label} pressed={selected.includes(key)}
              onClick={() => persist({...s, required_duties: selected.includes(key)
                ? selected.filter(item => item !== key) : [...selected, key]})} />;
          })}
        </Group>
        <Group label="Unclear requirements">
          <small className="finder-muted">Show uncertain matches as Maybe unless you exclude them here.</small>
          <Chip label="Exclude conflicting seniority signals" pressed={!!s.strict_seniority}
            onClick={() => persist({...s, strict_seniority: !s.strict_seniority})} />
          <Chip label="Exclude uncertain regional eligibility" pressed={!!s.strict_territory}
            onClick={() => persist({...s, strict_territory: !s.strict_territory})} />
        </Group>
        <Group label="Minimum pay">
          {amounts.map(pay => <Chip key={pay} label={payLabel(pay)} pressed={pay === s.salary_min}
            onClick={() => { setCustomPay(false); void persist({...s, salary_min: pay}); }} />)}
          <button type="button" aria-expanded={customPay} onClick={() => setCustomPay(!customPay)}>Custom</button>
          {customPay && <Range label="Minimum base salary" value={s.salary_min} min={0} max={300000} step={1000}
            display={payLabel(s.salary_min)} onChange={v => update('salary_min', v)} />}
          {s.salary_min > 0 && <Chip label="Require a published base range starting at my minimum or higher"
            pressed={!!s.require_published_floor}
            onClick={() => persist({...s, require_published_floor: !s.require_published_floor})} />}
        </Group>
        <Group label="Exclusions">
          {choices('excluded_title_terms', 'title term', ['Intern', 'Director', 'Contract', 'Night shift'])}
          {choices('excluded_companies', 'company')}
        </Group>
        <Group label="Companies">
          <Chip label="Prefer startups" pressed={s.prefer_startups}
            onClick={() => persist({...s, prefer_startups: !s.prefer_startups})} />
          {choices('preferred_companies', 'preferred company')}
        </Group>
        <details className="finder-more">
          <summary>Search settings<span>{s.routes.length} {s.routes.length === 1 ? 'source' : 'sources'}</span></summary>
          <Group label="Experience level">{chips('experience_levels', options.experience_levels)}</Group>
          <Group label="Sources">{chips('routes', Object.keys(options.routes), options.routes)}
            <label className="finder-inline"><input type="checkbox" checked={s.auto_apply_only ?? true}
              onChange={e => void persist({...s, auto_apply_only:e.target.checked})} /> Only jobs on supported application boards</label>
          </Group>
          <Group label="Posting age">
            <label className="finder-inline">Posted within
              <select value={s.posted_within_days ?? ''} onChange={e => persist({...s, posted_within_days: e.target.value ? Number(e.target.value) : null})}>
                {Object.entries(options.posted_within).map(([label, days]) => <option key={label} value={days ?? ''}>{label}</option>)}
                {!Object.values(options.posted_within).includes(s.posted_within_days) &&
                  <option value={s.posted_within_days ?? ''}>Past {s.posted_within_days} days</option>}
              </select></label>
          </Group>
          {!showSetup && profileSection}
        </details>
      </fieldset>
      {showSetup && profileSection}
      {(saveError || error || warning || !status.live_enabled) && <p role="alert" className="rv-message">
        {saveError || error || warning || <>Live runs are off. Enable live mode in <a href="/settings">Settings</a>.</>}
      </p>}
      <div className="rv-actions finder-submit">
        <p className="finder-muted finder-cap">Matching is free and uncapped.</p>
        <button type="button" className="rv-skip" disabled={busy || saving || uploading}
          onClick={() => void persist(s)}>Save criteria</button>
        <button className="rv-approve" type="submit" disabled={disabled}>Find new jobs</button>
      </div>
    </form></article>;
}

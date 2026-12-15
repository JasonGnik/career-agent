import { useRef, useState, type ReactNode } from 'react';
import type { FinderCriteria, FinderOptions, FinderProfile, FinderStatus } from '../types';
import { api } from '../api';
import { AddChoice, Chip, Group, RemovableChip } from './criteria-controls';
import { RuleControls } from './rule-controls';
import { ProfileSection } from './profile-section';
import { addRole, removeRole, resetRoles, selectionWarning, toggle } from './selections';

export function CriteriaForm({criteria, options, status, profile, busy, onFind, onImport, onStatus, error, children}: {
  criteria: FinderCriteria; options: FinderOptions; status: FinderStatus; profile: FinderProfile; busy: boolean;
  onFind: (criteria: FinderCriteria) => void; onImport: () => Promise<void>; onStatus: (status: FinderStatus) => void; error: string;
  children?: ReactNode;
}) {
  const [s, set] = useState(criteria);
  const [uploading, setUploading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [allRoles, setAllRoles] = useState(false);
  const [showSetup] = useState(!profile.facts.length);
  const writePending = useRef(false);
  async function persist(next: FinderCriteria, refreshStatus = false) {
    if (writePending.current) return;
    writePending.current = true;
    setSaving(true); setSaved(false); setSaveError('');
    try {
      const current = await api<FinderCriteria>('/finder/criteria', {method: 'PUT', body: JSON.stringify(next)});
      set(current); setSaved(true);
      if (refreshStatus) onStatus(await api<FinderStatus>('/finder/status'));
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : 'Could not save your changes.');
    } finally { writePending.current = false; setSaving(false); }
  }
  const warning = selectionWarning(s, !!profile.facts.length) || status.message;
  const disabled = busy || saving || uploading || !!warning || !status.ready;
  const roleNames = Object.keys(options.roles);
  const selected = [...s.role_categories, ...s.custom_roles];
  const compact = !allRoles && s.role_list.length > 5;
  const shown = compact ? (selected.length ? selected : s.role_list).slice(0, 3) : s.role_list;
  const profileSection = <details className="finder-more" open={showSetup}>
    <summary>Résumé and profile<span>{profile.facts.length} saved {profile.facts.length === 1 ? 'fact' : 'facts'}</span></summary>
    <ProfileSection profile={profile} live={status.live_enabled} busy={busy || uploading} onBusy={setUploading} onImport={onImport} />
  </details>;
  return <article className="rv-card finder-form">
    <header><h1>Search criteria</h1>
      <span role="status">{saving ? 'Saving…' : saved ? 'Saved ✓' : 'Saved criteria'}</span>
    </header>
    {children}
    <form onSubmit={e => {e.preventDefault(); if (!disabled) onFind(s);}}>
      <fieldset disabled={busy || saving} className="finder-controls" aria-busy={saving}>
        <Group label="Target roles">
          <small>Optional search terms for job boards. Missing details never remove a job.</small>
          {shown.map(role => {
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
        <RuleControls rules={s.rule_profile} catalog={options.rule_schema.$defs}
          update={changes => persist({...s, rule_profile: {...s.rule_profile, ...changes}})} />
        <details className="finder-more">
          <summary>Search settings<span>{s.routes.length} {s.routes.length === 1 ? 'source' : 'sources'}</span></summary>
          <Group label="Sources">
            {Object.entries(options.routes).map(([key, name]) => <Chip key={key} label={name} pressed={s.routes.includes(key)}
              onClick={() => persist({...s, routes: toggle(s.routes, key)}, true)} />)}
            <label className="finder-inline"><input type="checkbox" checked={s.auto_apply_only}
              onChange={e => void persist({...s, auto_apply_only:e.target.checked})} /> Only jobs on supported application boards</label>
          </Group>
          {!showSetup && profileSection}
        </details>
      </fieldset>
      {showSetup && profileSection}
      {(saveError || error || warning || !status.live_enabled) && <p role="alert" className="rv-message">
        {saveError || error || warning || <>Live runs are off. Enable live mode in <a href="/settings">Settings</a>.</>}
      </p>}
      <div className="rv-actions finder-submit">
        <p className="finder-muted finder-cap">{s.routes.some(route => ['greenhouse_site_search', 'ashby_site_search'].includes(route))
          ? 'Spend cap $' + status.run_cap_usd + ' per run' : 'Free filtering and ranking'}</p>
        <button type="button" className="rv-skip" disabled={busy || saving || uploading}
          onClick={() => void persist(s)}>Save criteria</button>
        <button className="rv-approve" type="submit" disabled={disabled}>Find new jobs</button>
      </div>
    </form></article>;
}

import { useRef, useState } from 'react';
import type { FinderCriteria, FinderOptions, FinderProfile, FinderStatus } from '../types';
import { api } from '../api';
import { AddChoice, Chip, Group, RemovableChip } from './criteria-controls';
import { RuleControls } from './rule-controls';
import { ProfileSection } from './profile-section';
import { searchPath } from './search-path';
import { addRole, removeRole, selectionWarning, toggle } from './selections';

export function CriteriaForm({criteria, options, onBack, status, profile, busy, onFind, onImport, error, searchId}: {
  criteria: FinderCriteria; options: FinderOptions; status: FinderStatus; profile: FinderProfile; busy: boolean;
  onFind: (criteria: FinderCriteria) => void; onImport: () => Promise<void>; error: string;
  onBack: (criteria: FinderCriteria) => void; searchId?: string;
}) {
  const [s, set] = useState(criteria);
  const [board, setBoard] = useState('');
  const boards = s.seed_boards ?? [];
  const [uploading, setUploading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [showSetup] = useState(!profile.facts.length);
  const writePending = useRef(false);
  async function persist(next: FinderCriteria) {
    if (writePending.current) return;
    writePending.current = true;
    setSaving(true); setSaved(false); setSaveError('');
    try {
      const current = await api<FinderCriteria>(searchPath('/finder/criteria', searchId), {method: 'PUT', body: JSON.stringify(next)});
      set(current); setSaved(true); return true;
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : 'Could not save your changes.');
    } finally { writePending.current = false; setSaving(false); }
  }
  async function follow() {
    if (!board.trim() || saving) return;
    const routes = s.routes.includes('ats_board_seed') ? s.routes : [...s.routes, 'ats_board_seed'];
    if (await persist({...s, routes, seed_boards: [...boards, board.trim()]})) setBoard('');
  }
  const warning = selectionWarning(s, !!profile.facts.length) || status.message;
  const disabled = busy || saving || uploading || !!warning || !status.ready;
  const roleNames = Object.keys(options.roles);
  const selected = [...s.role_categories, ...s.custom_roles];
  const searches = Object.entries(s.search_titles);
  const profileSection = <details className="finder-more" open={showSetup}>
    <summary>Résumé and profile<span>{profile.facts.length} saved {profile.facts.length === 1 ? 'fact' : 'facts'}</span></summary>
    <ProfileSection profile={profile} live={status.live_enabled} busy={busy || uploading} onBusy={setUploading} onImport={onImport} />
  </details>;
  return <article className="rv-card finder-form">
    <header><button type="button" disabled={saving || uploading} onClick={() => onBack(s)}>← Back to plan</button><h1>Search criteria</h1>
      <span role="status">{saving ? 'Saving…' : saved ? 'Saved ✓' : 'Saved criteria'}</span>
    </header>
    <form onSubmit={e => {e.preventDefault(); if (!disabled) onFind(s);}}>
      <fieldset disabled={busy || saving} className="finder-controls" aria-busy={saving}>
        <Group label="Target roles">
          {selected.map(role => <RemovableChip key={role} label={role} onRemove={() => persist(removeRole(s, role))} />)}
          <AddChoice noun="role" choices={[...s.role_list, ...roleNames, ...Object.values(options.roles).flat()]} selected={selected}
            onAdd={v => persist(addRole(s, v, roleNames))} />
          {searches.length > 0 && <details className="finder-preview">
            <summary>Titles Finder searches</summary>
            <dl>{searches.map(([role, titles]) => <div key={role}>
              <dt>{role}</dt><dd>{titles.join(' · ')}</dd>
            </div>)}</dl>
          </details>}
        </Group>
        <RuleControls rules={s.rule_profile} catalog={options.rule_schema.$defs}
          update={changes => persist({...s, rule_profile: {...s.rule_profile, ...changes}})} />
        <details className="finder-more">
          <summary>Search settings<span>{s.routes.length} {s.routes.length === 1 ? 'source' : 'sources'}</span></summary>
          <Group label="Sources">
            {Object.entries(options.routes).map(([key, name]) => <Chip key={key} label={name} pressed={s.routes.includes(key)}
              onClick={() => persist({...s, routes: toggle(s.routes, key)})} />)}
            <label className="finder-inline"><input type="checkbox" checked={s.auto_apply_only}
              onChange={e => void persist({...s, auto_apply_only:e.target.checked})} /> Only jobs on supported application boards</label>
          </Group>
          <Group label="Company boards">
            {boards.map(key => <RemovableChip key={key} label={key}
              onRemove={() => persist({...s, seed_boards: boards.filter(item => item !== key)})} />)}
            <div className="finder-rule-row">
              <input type="url" maxLength={2048} aria-label="Company board link" placeholder="Paste a company board link"
                value={board} onChange={e => setBoard(e.target.value)}
                onKeyDown={e => {if (e.key === 'Enter') {e.preventDefault(); void follow();}}} />
              <button type="button" disabled={!board.trim()} onClick={follow}>Follow board</button>
            </div>
            <small>{boards.length && !s.routes.includes('ats_board_seed')
              ? 'Paused. Turn on Startup ATS boards to resume daily checks.'
              : 'Follow Greenhouse, Lever or Ashby boards. Finder checks them first in daily ATS searches.'}</small>
          </Group>
          {!showSetup && profileSection}
        </details>
      </fieldset>
      {showSetup && profileSection}
      {(saveError || error || warning || !status.live_enabled) && <p role="alert" className="rv-message">
        {saveError || error || warning || <>Live runs are disabled on this server.</>}
      </p>}
      <div className="rv-actions finder-submit">
        <button type="button" className="rv-skip" disabled={busy || saving || uploading}
          onClick={() => void persist(s)}>Save criteria</button>
        <button className="rv-approve" type="submit" disabled={disabled}>Find new jobs</button>
      </div>
    </form></article>;
}

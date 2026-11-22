import { useState, type FormEvent } from 'react';
import type { FinderCriteria, FinderProfile, FinderStatus } from '../types';
import { lines, routes } from './progress';
import { ProfileSection } from './profile-section';

const listRows = (count: number) => Math.max(2, Math.min(6, count));
const listFields = {
  target_roles: ['Target roles', 'Roles you want to find, one per line.'],
  seed_titles: ['Seed titles', 'Optional starting titles for the rewrite.'],
  excluded_title_terms: ['Excluded title terms', 'Skip titles containing these words or phrases.'],
  locations: ['Locations', 'Cities for on-site or hybrid work.'],
  remote_regions: ['Remote regions', 'Eligible hiring regions, such as US. Leave blank for any region.'],
  must_have_keywords: ['Must-haves', 'Every phrase must appear in the title or description.'],
  dealbreakers: ['Dealbreakers', 'Skip a posting if it mentions any of these phrases.'],
};
const numberFields = {
  max_years_required: ['Max years required', 'Highest mandatory experience you accept.'],
  salary_min: ['Salary minimum', 'Annual base pay in USD. The judge flags stated pay below this.'],
  target_count: ['Target jobs', 'Number of new matches to save.'],
  posted_within_days: ['Posted within days', 'Leave blank to include undated openings.'],
  per_branch_search_budget: ['Searches per branch', 'Maximum paid searches per title and route.'],
  backlog_cap: ['Backlog cap', 'Maximum jobs kept in the ranked backlog.'],
  recency_bonus: ['Recency bonus', 'Maximum ranking points for a recent posting.'],
  tavily_credit_usd: ['Tavily credit price', 'USD estimate for one search credit.'],
};
export const needProfile = 'Upload your resume first. The fit judge needs it.';
export const needCriteria = 'Add at least one target role and a location or remote.';

export function CriteriaForm({ criteria, status, profile, busy, onFind, onImport, error }: {
  criteria: FinderCriteria; status: FinderStatus; profile: FinderProfile; busy: boolean;
  onFind: (criteria: FinderCriteria) => void; onImport: () => Promise<void>; error: string;
}) {
  const [uploading, setUploading] = useState(false);
  const [ready, setReady] = useState(!!(criteria.target_roles.length && (criteria.remote_ok || criteria.locations.length)));
  const [hasTarget, setTarget] = useState(criteria.target_count > 0);
  const [hasRoute, setRoute] = useState(criteria.enabled_routes.some(r => r in routes));
  function update(e: FormEvent<HTMLFormElement>) {
    const data = new FormData(e.currentTarget);
    setReady(!!(lines(data.get('target_roles')).length && (data.has('remote_ok') || lines(data.get('locations')).length)));
    setTarget(Number(data.get('target_count')) > 0);
    setRoute(data.has('enabled_routes'));
  }
  const warning = error || (!profile.facts.length ? needProfile : !ready ? needCriteria :
    !hasTarget ? 'Enter a target job count greater than zero.' : !hasRoute ? 'Select at least one search route.' : status.message);
  const disabled = busy || uploading || !ready || !hasTarget || !hasRoute || !profile.facts.length || !status.ready;
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (disabled) return;
    const data = new FormData(e.currentTarget);
    const next = { ...criteria, candidate_notes: String(data.get('candidate_notes') || ''), remote_ok: data.has('remote_ok'),
      enabled_routes: data.getAll('enabled_routes').map(String) };
    for (const key of Object.keys(listFields) as (keyof typeof listFields)[]) next[key] = lines(data.get(key));
    for (const key of Object.keys(numberFields) as (keyof typeof numberFields)[]) {
      if (key === 'max_years_required' || key === 'posted_within_days' || key === 'salary_min')
        next[key] = data.get(key) === '' ? null : Number(data.get(key));
      else next[key] = Number(data.get(key));
    }
    onFind(next);
  }
  function list(key: keyof typeof listFields) {
    const [label,hint] = listFields[key];
    return <label>{label}<textarea name={key} rows={listRows(criteria[key].length)}
      onInput={({currentTarget}) => { currentTarget.rows = listRows(currentTarget.value.split('\n').length); }}
      defaultValue={criteria[key].join('\n')} aria-label={label} required={key === 'target_roles'} /><small>{hint}</small></label>;
  }
  function numeric(key: keyof typeof numberFields) {
    const [label,hint] = numberFields[key];
    const optional = ['max_years_required','posted_within_days','salary_min'].includes(key);
    return <label>{label}<input name={key} aria-label={label} type="number" required={!optional}
      min={['target_count','backlog_cap'].includes(key) ? 1 : key === 'tavily_credit_usd' ? .000001 : 0}
      step={['recency_bonus','tavily_credit_usd'].includes(key) ? 'any' : 1} defaultValue={criteria[key] ?? ''} /><small>{hint}</small></label>;
  }
  return <article className="rv-card finder-form"><p className="rv-kicker">Finder</p><h1>Search criteria</h1>
    <ProfileSection profile={profile} live={status.live_enabled} busy={busy || uploading} onBusy={setUploading} onImport={onImport} />
    <form onSubmit={submit} onChange={update}>
      <fieldset disabled={busy} className="finder-fields"><legend>Role and location</legend>
        {list('target_roles')}{list('seed_titles')}{list('locations')}{list('remote_regions')}
        <label className="finder-remote"><input type="checkbox" name="remote_ok" defaultChecked={criteria.remote_ok} /> Include remote jobs</label>
      </fieldset>
      <fieldset disabled={busy} className="finder-fields"><legend>Fit criteria</legend>
        {list('excluded_title_terms')}{numeric('max_years_required')}{list('must_have_keywords')}{list('dealbreakers')}
        {numeric('salary_min')}<label>Candidate notes<textarea name="candidate_notes" rows={listRows(criteria.candidate_notes.split('\n').length)}
          onInput={({currentTarget}) => { currentTarget.rows = listRows(currentTarget.value.split('\n').length); }}
          maxLength={4000} defaultValue={criteria.candidate_notes} /><small>Level or context for the fit judge.</small></label>
      </fieldset>
      <fieldset disabled={busy} className="finder-fields"><legend>Search limits</legend>
        {numeric('target_count')}{numeric('posted_within_days')}{numeric('per_branch_search_budget')}{numeric('backlog_cap')}
        <div className="finder-route-options"><strong>Search routes</strong><small>Select employer feeds to search.</small>
          {Object.entries(routes).map(([route,label]) => <label key={route} className="finder-remote"><input type="checkbox" name="enabled_routes"
            value={route} defaultChecked={criteria.enabled_routes.includes(route)} />{label}</label>)}</div>
      </fieldset>
      <details className="finder-details"><summary>Ranking and cost settings</summary>
        <fieldset disabled={busy} className="finder-fields">{numeric('recency_bonus')}{numeric('tavily_credit_usd')}</fieldset></details>
      {warning && <p role="alert" className="rv-message">{warning}</p>}
      <div className="rv-actions finder-submit"><button className="rv-approve" type="submit" disabled={disabled}>Find jobs</button></div>
      <p className="finder-muted finder-cap">Spend cap ${status.run_cap_usd} per run</p>
    </form></article>;
}

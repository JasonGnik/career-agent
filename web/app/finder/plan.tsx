import { JobLink } from './job-link';
import { AddChoice } from './criteria-controls';
import { ClearJobs } from './clear-jobs';
import Link from 'next/link';
import { ArrowRight } from 'lucide-react';
import { reviewable, type Deck } from '../apply/state';
import type { FinderCriteria, FinderOptions, FinderRun, RuleCatalog } from '../types';
import { active, type Progress } from './progress';
import { placeName } from './locations';
import { RunProgress } from './run-progress';
import { defaultSearch, searchPath } from './search-path';

function Criteria({criteria, options}: {criteria: FinderCriteria; options: FinderOptions}) {
  const rules = criteria.rule_profile;
  function names(key: keyof RuleCatalog, values: string[], all?: string) {
    const choices = options.rule_schema.$defs[key].oneOf;
    if (key === 'place') return values.map(value => placeName(choices, value)).join(' · ');
    if (all && choices.every(choice => values.includes(choice.const))) return all;
    return values.map(value => choices.find(option => option.const === value)?.title ?? value).join(' · ');
  }
  const roles = [...criteria.role_categories, ...criteria.custom_roles];
  const local = rules.work_modes.filter(mode => mode !== 'remote');
  const places = rules.locations.tiers.flat().filter(place => place.startsWith('remote_')
    ? rules.work_modes.includes('remote') : local.length > 0);
  const modes = places.some(place => !place.startsWith('remote_')) ? local : [];
  const pay = rules.pay.minimum_annual_usd;
  return <dl className="plan-criteria">
    <div><dt>Roles</dt><dd>{roles.length > 3 ? <details>
      <summary>{roles.slice(0, 3).join(' · ')} · {roles.length - 3} more</summary>
      {roles.slice(3).join(' · ')}
    </details> : roles.join(' · ') || names('job_family', [...rules.families.wanted, ...rules.families.nearby]) || 'Choose a role'}</dd></div>
    <div><dt>Where</dt><dd>{[names('place', places), names('mode', modes)].filter(Boolean).join(' · ') || 'Choose a location'}</dd></div>
    <div><dt>Filters</dt><dd>{[names('level', rules.levels.keep, 'All levels'), names('employment_type', rules.employment_types, 'All job types'),
      pay > 0 && '$' + pay.toLocaleString('en-US') + '+', names('posted_window', [rules.posting_age])].filter(Boolean).join(' · ')}</dd></div>
  </dl>;
}

export function SearchPlan({criteria, options, run, view, deck, busy, warning, error, addTarget, start, edit, searchId, onCleared, cleared}: {
  criteria: FinderCriteria; options: FinderOptions; run: FinderRun | null; view: Progress; deck?: Deck;
  busy: boolean; warning: string; addTarget: (role: string) => void; error: string; start: () => void; edit: () => void;
  searchId: string; onCleared: (count: number) => Promise<void>; cleared: number;
}) {
  const missingRole = warning === 'Add a target role to start searching.';
  const weekly = deck?.weekly;
  const daily = weekly && Math.ceil(weekly.limit / 7);
  const saved = run?.outcome?.saved;
  const searching = run && active(run);
  const reviewing = deck?.cards.filter(reviewable).length ?? 0;
  const preparing = !!deck?.counts.preparing;
  return <section className="search-plan">
    <h1>{searching ? 'Finding jobs…' : 'Find jobs'}</h1>
    {weekly && <div className="plan-target">
      <div>
        <h2 className="flow-label">Weekly target</h2>
        <p><strong>{weekly.limit.toLocaleString('en-US')}</strong> {weekly.limit === 1 ? 'review' : 'reviews'}</p>
        <p>{weekly.picked} of {weekly.limit} picked this week</p>
        <p>Finder looks for {daily} {daily === 1 ? 'job' : 'jobs'} per day.</p>
      </div>
      {searchId === defaultSearch && <Link href="/interview#target">Edit weekly target</Link>}
    </div>}
    {(run?.pool_count != null || saved != null) && <p className="plan-result" role="status">
      {run?.pool_count != null ? `${run.pool_count} of ${run.target_count} jobs found` : `${saved} ${saved === 1 ? 'job' : 'jobs'} found last search`}
    </p>}
    {searching ? <>
      <RunProgress run={run} view={view}/>
      {run.selections && <Criteria criteria={run.selections} options={options}/>}
      <div className="plan-links"><Link href={searchPath('/apply', searchId)}>Review jobs <ArrowRight size={16}/></Link>
        <small>Search continues in the background.</small></div>
    </> : <>
      <Criteria criteria={criteria} options={options}/>
      {warning && <div className="plan-actions"><p role="alert">{warning}</p>
        {missingRole && <AddChoice noun="role"
          choices={[...criteria.role_list, ...Object.keys(options.roles), ...Object.values(options.roles).flat()]}
          selected={[]} onAdd={addTarget}/>}
      </div>}
      {run && <div className="plan-result">
        {run.status !== 'completed' || !!run.outcome?.failed_feeds ? <p role="alert">{run.message || 'Search stopped. Try again.'}</p> : null}
        {(run.pool_count ?? saved) === 0 && <p>No new matches. Try widening your locations or posting dates.</p>}
      </div>}
      <div className="plan-actions">
        {(reviewing > 0 || preparing) &&
          <Link className="primary-button" href={searchPath('/apply', searchId)}>{reviewing ? 'Review jobs' : 'See applications being prepared'} <ArrowRight size={17}/></Link>}
        {missingRole && reviewing > 0 && <small>{reviewing} {reviewing === 1 ? 'job is' : 'jobs are'} already in your queue.</small>}
        {!missingRole && <button className={reviewing || preparing ? undefined : 'primary-button'} disabled={busy || !!warning} onClick={start}>
          {busy ? 'Starting…' : run ? 'Find new jobs' : 'Find jobs'}
        </button>}
        <button onClick={edit} disabled={busy}>Change search filters</button>
      </div>
      <JobLink searchId={searchId} />
      <ClearJobs searchId={searchId} count={deck?.clearable_count} label="Clear found jobs" disabled={busy} onCleared={onCleared}/>
      {cleared > 0 && <p className="plan-result" role="status">Cleared {cleared} {cleared === 1 ? 'job' : 'jobs'}.</p>}
    </>}
    {error && <p role="alert">{error}</p>}
  </section>;
}

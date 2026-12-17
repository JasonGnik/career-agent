import Link from 'next/link';
import { ArrowRight } from 'lucide-react';
import { reviewable, type Deck } from '../apply/state';
import { CheckPostings } from '../apply/check-postings';
import { WeeklyTarget } from '../apply/weekly-target';
import type { FinderCriteria, FinderOptions, FinderRun, RuleCatalog } from '../types';
import { active, type Progress } from './progress';
import { RunProgress } from './run-progress';
import { RunOutcome } from './run-outcome';
import { searchPath } from './search-path';

function Criteria({criteria, options}: {criteria: FinderCriteria; options: FinderOptions}) {
  const rules = criteria.rule_profile;
  const names = (key: keyof RuleCatalog, values: string[]) => values.map(value =>
    options.rule_schema.$defs[key].oneOf.find(option => option.const === value)?.title ?? value).join(' · ');
  const roles = [...criteria.role_categories, ...criteria.custom_roles];
  const places = rules.locations.tiers.flat();
  const modes = rules.work_modes.filter(mode => mode !== 'remote' || !places.some(place => place.startsWith('remote_')));
  const pay = rules.pay.minimum_annual_usd;
  return <dl className="plan-criteria">
    <div><dt>Roles</dt><dd>{roles.join(' · ') || names('job_family', [...rules.families.wanted, ...rules.families.nearby]) || 'Choose a role'}</dd></div>
    <div><dt>Where</dt><dd>{[names('place', places), names('mode', modes)].filter(Boolean).join(' · ') || 'Choose a location'}</dd></div>
    <div><dt>Filters</dt><dd>{[names('level', rules.levels.keep), names('employment_type', rules.employment_types),
      pay > 0 && '$' + pay.toLocaleString('en-US') + '+', names('posted_window', [rules.posting_age])].filter(Boolean).join(' · ')}</dd></div>
  </dl>;
}

export function SearchPlan({criteria, options, run, view, deck, busy, warning, error, start, edit, refresh, searchId}: {
  criteria: FinderCriteria; options: FinderOptions; run: FinderRun | null; view: Progress; deck?: Deck;
  busy: boolean; warning: string; error: string; start: () => void; edit: () => void; refresh: () => Promise<void>;
  searchId: string;
}) {
  const weekly = deck?.weekly;
  const saved = run?.outcome?.saved;
  const pace = weekly?.daily_limit ?? weekly?.limit;
  const searching = run && active(run);
  const reviewing = deck?.cards.some(reviewable);
  const preparing = !!deck?.counts.preparing;
  return <section className="search-plan">
    <h1>{searching ? 'Finding jobs…' : 'Find jobs'}</h1>
    {searching ? <p>I’ll rank the matches and open your applications when they’re ready.</p> :
      <p>Matching jobs posted in the last 3 days come first.</p>}
    {(run?.pool_count != null || saved != null || pace != null) && <div className="plan-numbers">
      {(run?.pool_count != null || saved != null) && <div aria-live="polite"><strong>{run?.pool_count ?? saved}</strong>
        {run?.pool_count != null ? ` of ${run.target_count} jobs found` : 'jobs found last search'}</div>}
      {pace != null && <div><strong>{pace.toLocaleString('en-US')}</strong>
        {weekly?.daily_limit ? 'reviews per day' : 'reviews per week'}</div>}
    </div>}
    {searching ? <>
      <RunProgress run={run} view={view}/>
      <div className="plan-links"><Link href={searchPath('/apply', searchId)}>Review jobs <ArrowRight size={16}/></Link>
        <small>Search continues in the background.</small></div>
    </> : <>
      <Criteria criteria={criteria} options={options}/>
      {warning && <p role="alert">{warning}</p>}
      {run && <div className="plan-result">
        {run.status !== 'completed' || !!run.outcome?.failed_feeds ? <p role="alert">{run.message || 'Search stopped. Try again.'}</p> : null}
        {(run.pool_count ?? saved) === 0 && <p>No new matches. Try widening your locations or posting dates.</p>}
        <details><summary>Search results details</summary><RunOutcome run={run}/></details>
      </div>}
      <div className="plan-actions">
        {(reviewing || preparing) &&
          <Link className="primary-button" href={searchPath('/apply', searchId)}>{reviewing ? 'Review jobs' : 'See applications being prepared'} <ArrowRight size={17}/></Link>}
        <button className={reviewing || preparing ? undefined : 'primary-button'} disabled={busy || !!warning} onClick={start}>
          {busy ? 'Starting…' : run ? 'Find new jobs' : 'Find jobs'}
        </button>
        <button onClick={edit} disabled={busy}>Change search filters</button>
      </div>
      <details className="plan-options">
        <summary>More search options</summary>
        <div className="plan-links">
          {run && <Link href={searchPath('/finder?view=results', searchId)}>Browse all results</Link>}
          <Link href="/finder/label">Label jobs</Link>
          <Link href="/interview#review">Review profile</Link>
          {weekly && <WeeklyTarget weekly={weekly} onSaved={refresh} onConflict={refresh} searchId={searchId} showProgress={false}/>}
          <CheckPostings refresh={refresh} searchId={searchId}/>
        </div>
      </details>
    </>}
    {error && <p role="alert">{error}</p>}
  </section>;
}

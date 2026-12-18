import { useRef } from 'react';
import Link from 'next/link';
import { ArrowRight } from 'lucide-react';
import { reviewable, type Deck } from '../apply/state';
import type { FinderCriteria, FinderOptions, FinderRun, RuleCatalog } from '../types';
import { active, type Progress } from './progress';
import { RunProgress } from './run-progress';
import { defaultSearch, searchPath } from './search-path';

function Criteria({criteria, options}: {criteria: FinderCriteria; options: FinderOptions}) {
  const rules = criteria.rule_profile;
  function names(key: keyof RuleCatalog, values: string[], all?: string) {
    const choices = options.rule_schema.$defs[key].oneOf;
    if (all && choices.every(choice => values.includes(choice.const))) return all;
    return values.map(value => choices.find(option => option.const === value)?.title ?? value).join(' · ');
  }
  const roles = [...criteria.role_categories, ...criteria.custom_roles];
  const places = rules.locations.tiers.flat();
  const modes = rules.work_modes.filter(mode => mode !== 'remote' || !places.some(place => place.startsWith('remote_')));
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

export function SearchPlan({criteria, options, run, view, deck, pending, warning, error, start, edit, searchId, clear, cleared}: {
  criteria: FinderCriteria; options: FinderOptions; run: FinderRun | null; view: Progress; deck?: Deck;
  pending: 'search' | 'clear' | null; warning: string; error: string; start: () => void; edit: () => void;
  searchId: string; clear: (count: number) => void; cleared: number;
}) {
  const confirmation = useRef<HTMLDialogElement>(null);
  const busy = !!pending;
  const count = deck?.clearable_count ?? 0;
  const weekly = deck?.weekly;
  const saved = run?.outcome?.saved;
  const searching = run && active(run);
  const reviewing = deck?.cards.some(reviewable);
  const preparing = !!deck?.counts.preparing;
  return <section className="search-plan">
    <h1>{searching ? 'Finding jobs…' : 'Find jobs'}</h1>
    {weekly && <div className="plan-target">
      <div>
        <h2 className="flow-label">Weekly target</h2>
        <p><strong>{weekly.limit.toLocaleString('en-US')}</strong> {weekly.limit === 1 ? 'review' : 'reviews'}{weekly.daily_limit && ` · ${weekly.daily_limit} per day`}</p>
      </div>
      {searchId === defaultSearch && <Link href="/interview#target">Edit weekly target</Link>}
    </div>}
    {(run?.pool_count != null || saved != null) && <p className="plan-result" role="status">
      {run?.pool_count != null ? `${run.pool_count} of ${run.target_count} jobs found` : `${saved} ${saved === 1 ? 'job' : 'jobs'} found last search`}
    </p>}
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
      </div>}
      <div className="plan-actions">
        {(reviewing || preparing) &&
          <Link className="primary-button" href={searchPath('/apply', searchId)}>{reviewing ? 'Review jobs' : 'See applications being prepared'} <ArrowRight size={17}/></Link>}
        <button className={reviewing || preparing ? undefined : 'primary-button'} disabled={busy || !!warning} onClick={start}>
          {pending === 'search' ? 'Starting…' : run ? 'Find new jobs' : 'Find jobs'}
        </button>
        <button onClick={edit} disabled={busy}>Change search filters</button>
      </div>
      {count > 0 && <div className="plan-links">
        <button disabled={busy} onClick={() => confirmation.current?.showModal()}>
          {pending === 'clear' ? 'Clearing…' : 'Clear found jobs'}
        </button>
        <dialog ref={confirmation} aria-labelledby="clear-title" aria-describedby="clear-detail">
          <h2 id="clear-title">Clear {count.toLocaleString('en-US')} found {count === 1 ? 'job' : 'jobs'}?</h2>
          <p id="clear-detail">This removes unapplied jobs and their review drafts from this search.
            Your profile, interview, writing samples and tracked applications stay intact. You can’t undo this.</p>
          <form method="dialog" className="plan-actions">
            <button>Cancel</button>
            <button onClick={() => clear(count)}>Clear found jobs</button>
          </form>
        </dialog>
      </div>}
      {cleared > 0 && <p className="plan-result" role="status">Cleared {cleared} {cleared === 1 ? 'job' : 'jobs'}.</p>}
    </>}
    {error && <p role="alert">{error}</p>}
  </section>;
}

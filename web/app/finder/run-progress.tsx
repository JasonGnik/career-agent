import Link from 'next/link';
import { levelLabel } from '../posting-level';
import { ReasonCounts, RunOutcome } from './run-outcome';
import type { FinderCounts, FinderRun } from '../types';
import { active, poolProgress, type Progress, routes, routeTotals, stages, recentBranches } from './progress';
import { searchPath } from './search-path';

function dollars(n: number) { return '$' + n.toFixed(4); }

function CostRow({ name, c, showJudgments }: { name: string; c: FinderCounts; showJudgments: boolean }) {
  return <tr><th scope="row">{name}</th>{[c.scanned ?? '—',c.jobs_found,c.unique,c.passed_filter,
    ...(showJudgments ? [c.judged,c.judge_invalid ?? '—'] : []),c.good_saved,dollars(c.llm_usd),c.good_saved ? dollars(c.llm_usd / c.good_saved) : '—'].map((v,i) => <td key={i}>{v}</td>)}</tr>;
}

type RunView = { run: FinderRun; view: Progress };

export function SearchSummary({ run, view, searchId }: RunView & {searchId?: string}) {
  const running = active(run);
  const saved = run.outcome?.saved;
  const count = poolProgress(run) ?? (saved != null ? `${saved} ${saved === 1 ? 'job' : 'jobs'} saved` : null);
  const label = {
    queued: 'Search queued', running: 'Finding jobs', completed: 'Last search',
    partial: 'Partial results', failed: 'Search failed', interrupted: 'Search interrupted',
  }[run.status];
  const summary = <span aria-live="polite">{label}{count && ` · ${count}`}
    {!running && run.preparation && run.pool_count == null && ` · ${run.preparation.found} found across searches`}
    {!running && run.preparation && ` · ${run.preparation.picked} picked for preparation`}
  </span>;
  const warning = !running && (run.status !== 'completed' || !!run.outcome?.failed_feeds) && run.message;
  return <>
    <div className="finder-summary">
      <Link href={searchPath('/apply', searchId)}>Review jobs <span aria-hidden>→</span></Link>
      {running || run.outcome ? <details key={run.id}>
        <summary>{summary}</summary>
        {running ? <RunProgress run={run} view={view} /> : <RunOutcome run={run} />}
      </details> : summary}
      {!running && run.preview && <p className="finder-run-summary">
        {run.preview.company} · <strong>{run.preview.title}</strong> · {levelLabel(run.preview.posting_level)}
      </p>}
      {!running && <div className="finder-search-links"><Link href={searchPath('/finder?view=results', searchId)}>Browse results</Link></div>}
    </div>
    {warning && <p role="alert" className="rv-message">{warning}</p>}
  </>;
}

export function RunProgress({ run, view }: RunView) {
  const totals = routeTotals(view, run.routes);
  const branches = recentBranches(view).sort((a, b) => a.title.localeCompare(b.title) || a.route.localeCompare(b.route));
  const showJudgments = totals.overall.judged > 0;
  return <>
    <ol className="finder-steps" aria-label="Search progress">{stages.map((stage,i) => <li key={stage}
      data-lit={i <= stages.indexOf(view.stage)} aria-current={stage === view.stage ? 'step' : undefined}>
      <span>{stage}</span>
    </li>)}</ol>
    <div className="finder-route-chips">{run.routes.map(route =>
      <small key={route} title="Jobs saved">{routes[route] || route} · {totals.routes[route]?.good_saved ?? 0}</small>)}</div>
    {branches.length > 0 && <table className="finder-branches" aria-label="Recent search branches">
      <thead><tr><th>Role family</th><th>Status</th><th>Listings</th><th>Saved</th></tr></thead>
      <tbody>{branches.map(b => {
        const titles = b.title.split(' / ');
        const {jobs_found, good_saved, judged} = b.counts;
        return <tr key={b.route + '/' + b.title}>
          <th scope="row">
            <span className="finder-family" tabIndex={0} aria-label={routes[b.route] + ' · ' + b.title}>
              <span>{titles[0]}</span>{titles.length > 1 && <small>+{titles.length - 1}</small>}
              <span role="tooltip">
                {routes[b.route]} · {b.title}
                <small>{jobs_found} {jobs_found === 1 ? 'listing' : 'listings'}{judged > 0 && ' · ' + judged + ' judged'} · {good_saved} saved</small>
              </span>
            </span>
          </th>
          <td title={b.status}>{b.status.split(' · ')[0]}</td>
          <td>{jobs_found}</td>
          <td>{good_saved}
            <span className="finder-ratio" aria-hidden="true">
              <span style={{width: Math.min(100, 100 * good_saved / Math.max(1, jobs_found)) + '%'}}/>
            </span>
          </td>
        </tr>;
      })}</tbody>
    </table>}
    <details className="finder-details"><summary>Details</summary>
      <p className="finder-ticker" role="status">{view.latest}</p>
      <p>Spent {dollars(totals.overall.llm_usd)}{totals.overall.held_usd > 0 &&
        ' · ' + dollars(totals.overall.held_usd) + ' reserved'}</p>
      <div className="finder-table"><table aria-label="Route comparison"><thead><tr>
        {['Route','Scanned','Listings','Unique','Passed',...(showJudgments ? ['Judged','Invalid'] : []),'Saved','Cost','Cost / saved'].map(v => <th key={v}>{v}</th>)}
      </tr></thead><tbody>{Object.entries(totals.routes).map(([r,c]) => <CostRow showJudgments={showJudgments} key={r} name={routes[r] || r} c={c} />)}</tbody>
      <tfoot><CostRow showJudgments={showJudgments} name="Overall" c={totals.overall} /></tfoot></table></div>
      <ReasonCounts counts={view.reasons} />
    </details>
  </>;
}

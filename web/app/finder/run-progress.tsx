import { ReasonCounts } from './run-outcome';
import type { FinderCounts, FinderRun } from '../types';
import { type Progress, routes, routeTotals, stages, recentBranches } from './progress';

function dollars(n: number) { return '$' + n.toFixed(4); }

function CostRow({ name, c }: { name: string; c: FinderCounts }) {
  const cost = c.llm_usd + c.search_usd;
  return <tr><th scope="row">{name}</th>{[c.scanned ?? '—',c.jobs_found,c.unique,c.passed_filter,c.judged,c.judged_fit,c.judged_stretch,
    c.judge_invalid ?? '—',c.good_saved,dollars(cost),c.good_saved ? dollars(cost / c.good_saved) : '—'].map((v,i) => <td key={i}>{v}</td>)}</tr>;
}

export function RunProgress({ run, view, error }: { run: FinderRun; view: Progress; error: string }) {
  const totals = routeTotals(view, run.routes);
  return <article className="rv-card"><p className="rv-kicker">Finder</p><h1>Finding jobs</h1>
    <ol className="finder-steps" aria-label="Search progress">{stages.map((stage,i) => <li key={stage}
      data-lit={i <= stages.indexOf(view.stage)} aria-current={stage === view.stage ? 'step' : undefined}>
      <span>{stage}</span>
      {stage === 'Searching' && <div className="finder-route-chips">{Object.entries(routes).filter(([route]) => run.routes.includes(route)).map(([route, label]) =>
        <small key={route} title={run.routes.includes(route) ? 'Jobs saved' : 'Route disabled'}>{label} · {totals.routes[route]?.good_saved ?? 0}</small>)}</div>}
    </li>)}</ol>
    <p className="finder-ticker" role="status" title={view.latest}>{view.latest}</p>
    {Object.keys(view.branches).length > 0 && <ul className="finder-branches" aria-label="Recent search branches">
      {recentBranches(view).map(b => <li key={b.route + '/' + b.title} data-done={b.done}>
        <span>{routes[b.route]} · {b.title}</span><small>{b.status}</small>
        <small>{b.counts.jobs_found} found · {b.counts.judged} judged · {b.counts.good_saved} saved</small>
      </li>)}</ul>}
    {error && <p className="rv-message" role="alert">{error}</p>}
    <details className="finder-details"><summary>Details</summary>
      <p>Spent {dollars(totals.overall.llm_usd + totals.overall.search_usd)}{totals.overall.held_usd > 0 &&
        ' · ' + dollars(totals.overall.held_usd) + ' reserved'}</p>
      <div className="finder-table"><table aria-label="Route comparison"><thead><tr>
        {['Route','Scanned','Title-matched','Unique','Passed','Judged','Fit','Stretch','Invalid','Saved','Cost','Cost / saved'].map(v => <th key={v}>{v}</th>)}
      </tr></thead><tbody>{Object.entries(totals.routes).map(([r,c]) => <CostRow key={r} name={routes[r] || r} c={c} />)}</tbody>
      <tfoot><CostRow name="Overall" c={totals.overall} /></tfoot></table></div>
      <ReasonCounts counts={view.reasons} />
    </details>
  </article>;
}

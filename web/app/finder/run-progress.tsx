import type { FinderRun } from '../types';
import { type Progress, routes, routeTotals, stages, recentBranches } from './progress';

export function RunProgress({ run, view }: {run: FinderRun; view: Progress}) {
  const totals = routeTotals(view, run.routes);
  const branches = recentBranches(view).sort((a, b) => a.title.localeCompare(b.title) || a.route.localeCompare(b.route));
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
    <p className="finder-ticker" role="status">{view.latest}</p>
  </>;
}

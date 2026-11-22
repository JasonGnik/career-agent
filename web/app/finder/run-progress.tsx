import type { FinderCounts, FinderRun } from '../types';
import { type Progress, routeTotals, sources } from './progress';
import { ActivityTicker, RunGraph } from './run-graph';

function usd(value: number) { return '$' + value.toFixed(5); }

function CostRow({ label, counts }: { label: string; counts: FinderCounts }) {
  const c = counts;
  return <tr><th scope="row">{label}</th>{[c.jobs_found, c.unique, c.passed_filter, c.judged_fit, c.judged_stretch,
    c.good_saved, usd(c.llm_usd), usd(c.search_usd), usd(c.held_usd),
    c.good_saved ? usd((c.search_usd + c.llm_usd) / c.good_saved) : '—'].map((v, i) => <td key={i}>{v}</td>)}</tr>;
}

export function RunProgress({ run, progress }: { run: FinderRun; progress: Progress }) {
  const totals = routeTotals(progress, run.routes);
  return <section className="finder-progress" aria-label="Run progress">
    <div className="finder-heading"><h2>Run progress</h2><span className="finder-pill" role="status">{run.status}</span></div>
    <p>{totals.overall.good_saved} of {run.target_count} jobs saved · {run.message}</p>
    {progress.errors.map(message => <p key={message} role="alert">{message}</p>)}
    {Object.entries(progress.disabled).map(([name, reason]) => <p key={name}>{reason}</p>)}
    <div className="flow-workspace"><RunGraph run={run} progress={progress} /><ActivityTicker progress={progress} /></div>
    <h3>Route comparison</h3>
    <div className="finder-scroll"><table aria-label="Route comparison"><thead><tr>{['Route', 'Found', 'Unique', 'Passed',
      'Fit', 'Stretch', 'Saved', 'Model USD', 'Search USD', 'Held USD', 'USD / saved'].map(h => <th key={h} scope="col">{h}</th>)}</tr></thead>
      <tbody>{Object.entries(totals.routes).map(([key, counts]) => <CostRow key={key} label={sources[key] || key} counts={counts} />)}</tbody>
      <tfoot><CostRow label="Overall" counts={totals.overall} /></tfoot></table></div>
  </section>;
}

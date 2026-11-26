import type { FinderRun } from '../types';

const number = new Intl.NumberFormat('en-US');
const dollars = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });

export function ReasonCounts({counts}: {counts?: Record<string, number>}) {
  if (!counts || !Object.keys(counts).length) return null;
  return <dl className="finder-reasons" aria-label="Reasons jobs were passed over">
    {Object.entries(counts).sort((a,b) => b[1] - a[1]).map(([reason,n]) =>
      <div key={reason}><dt>{reason}</dt><dd>{number.format(n)}</dd></div>)}</dl>;
}

export function RunOutcome({ run }: { run: FinderRun | null }) {
  if (!run) return null;
  const result = run.outcome;
  const warning = (['partial', 'failed', 'interrupted'].includes(run.status) || !!result?.failed_feeds) && run.message;
  return <>
    {result && <p className="finder-run-summary" aria-label="Search summary">Scanned {number.format(result.scanned)} {result.scanned === 1 ? 'job' : 'jobs'}{result.title_matched !== undefined && ' · ' + number.format(result.title_matched) + ' title-matched'} · {number.format(result.judged)} judged · {number.format(result.saved)} saved · <span title="Estimated spend">{dollars.format(result.cost_usd)}</span></p>}
    {warning && <p role="alert" className="rv-message">{warning}</p>}
    {result && (result.saved === 0 || !!Object.keys(result.reason_counts ?? {}).length) && <p className="finder-muted">{result.top_reasons.length
      ? 'Top reasons jobs were passed over — ' + result.top_reasons.map(r => r + (result.reason_counts?.[r] ? ' (' + number.format(result.reason_counts[r]) + ')' : '')).join(', ') + '.'
      : result.scanned === 0 ? 'No job listings were scanned.' : 'No rejection reasons were recorded.'}</p>}
    {result?.reason_counts && Object.keys(result.reason_counts).length > 0 && <details className="finder-details">
      <summary>Details</summary><ReasonCounts counts={result.reason_counts} /></details>}
  </>;
}

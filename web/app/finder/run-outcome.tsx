import type { FinderRun } from '../types';

const number = new Intl.NumberFormat('en-US');
const dollars = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });

export function RunOutcome({ run }: { run: FinderRun | null }) {
  if (!run) return null;
  const result = run.outcome;
  const warning = (['partial', 'failed', 'interrupted'].includes(run.status) || !!result?.failed_feeds) && run.message;
  return <>
    {result && <p className="finder-run-summary" aria-label="Search summary">Scanned {number.format(result.scanned)} {result.scanned === 1 ? 'job' : 'jobs'} · {number.format(result.judged)} judged · {number.format(result.saved)} saved · <span title="Estimated spend">{dollars.format(result.cost_usd)}</span></p>}
    {warning && <p role="alert" className="rv-message">{warning}</p>}
    {result?.saved === 0 && <p className="finder-muted">{result.top_reasons.length
      ? 'Top reasons jobs were passed over — ' + result.top_reasons.join(', ') + '.'
      : result.scanned === 0 ? 'No job listings were scanned.' : 'No rejection reasons were recorded.'}</p>}
  </>;
}

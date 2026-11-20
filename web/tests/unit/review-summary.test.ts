import assert from 'node:assert/strict';
import test from 'node:test';
import type { CriteriaMatch } from '../../app/types';
import { criterionSummary, fitSummary, payLabel } from '../../app/review/summary';

type Criterion = CriteriaMatch['items'][number];

test('an explicit fit score takes priority, including zero; an unscored assessment uses its label', () => {
  const fit = { label: 'strong_match', reasons: [], score: 86 };
  assert.equal(fitSummary({}, fit), 'Fit 86');
  assert.equal(fitSummary({ fit_score: 0 }, fit), 'Fit 0');
  assert.equal(fitSummary({}, { ...fit, score: NaN }), 'Strong fit');
  assert.equal(fitSummary({}), 'Fit unknown');
});

test('travel summaries preserve the inclusive limit from the frozen comparison', () => {
  const item: Criterion = { criterion: 'travel_limit', status: 'miss',
    detail: 'Travel up to 30% vs your limit 25%.', job_evidence: 'up to 30% travel' };
  assert.deepEqual(criterionSummary(item), {
    label: 'Travel up to 30%', detail: 'your limit is 25%', flag: 'Travel 30%, your max is 25%',
  });
});

test('annual salary summaries use the posting range only when it matches the packet comparison', () => {
  const item: Criterion = { criterion: 'salary_floor', status: 'met', job_evidence: '185000 USD annual',
    detail: 'Posted maximum 185000 USD vs your annual floor 160000 USD.' };
  const job = { salary_currency: 'USD', salary_period: 'year', salary_min: 165000, salary_max: 185000 };
  assert.deepEqual(criterionSummary(item, job), { label: '$160k+', detail: 'this role is $165–185k' });
  assert.equal(criterionSummary(item, { ...job, salary_max: 250000 }).detail, 'up to $185k');
  assert.equal(criterionSummary(item, { ...job, salary_currency: 'CAD' }).detail, 'up to $185k');
  assert.equal(criterionSummary(item, { ...job, salary_period: 'hour' }).detail, 'up to $185k');
  assert.equal(payLabel({ salary_currency: 'USD', salary_max: 42.75, salary_period: 'hour' }), 'up to $42.75 / hour');
});

test('location choices, conflicting dates and unresolved criteria keep their meaning', () => {
  const location: Criterion = { criterion: 'locations', status: 'met', job_evidence: 'Chicago / Remote',
    detail: 'Chicago / Remote compared with Chicago, remote.' };
  assert.equal(criterionSummary(location).label, 'Chicago or remote');
  const start: Criterion = { criterion: 'start_date', status: 'miss', job_evidence: '2026-12-04',
    detail: 'Job start 2026-12-04 vs your earliest date 2027-01-15.' };
  assert.deepEqual(criterionSummary(start), { label: 'Starts Dec 4, 2026', detail: 'available from Jan 15, 2027' });
  const unknown: Criterion = { ...location, status: 'unknown', detail: 'Hiring eligibility is unclear.' };
  assert.equal(criterionSummary(unknown).detail, unknown.detail);
  const other = { ...location, detail: 'Only within the city limits.' };
  assert.equal(criterionSummary(other).detail, other.detail);
});

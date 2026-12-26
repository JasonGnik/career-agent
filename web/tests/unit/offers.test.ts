import assert from 'node:assert/strict';
import test from 'node:test';
import { counterDraft } from '../../app/tracker/offers';

test('offer drafts quote only the amount, currency and period the user chose', () => {
  const job = {company: 'Sample', title: 'Analyst', salary: 'USD 90,000–120,000'};
  for (const invalid of ['', '0', '-10', '1,20', '1e6', '10.333', '$120000'])
    assert.equal(counterDraft(job, invalid, 'USD', 'annual'), '');
  assert.match(counterDraft(job, '110,000', 'USD', 'annual'), /annual base salary of USD 110,000/);
  const hourly = counterDraft(job, '54.75', 'CAD', 'hourly');
  assert.match(hourly, /base rate of CAD 54.75 per hour/);
  assert.doesNotMatch(hourly, /USD|120,000/);
});

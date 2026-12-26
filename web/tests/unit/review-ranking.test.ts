import assert from 'node:assert/strict';
import test from 'node:test';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {DossierHeader} from '../../app/apply/dossier';

test('recent job priority never inflates the fit percentage', () => {
  const job = {company: 'Studio', title: 'Analyst', location: 'Remote', url: 'https://example.org/job',
    overall: 91, rank_score: 111, rank_reason: '+20 points for a posting from the past 7 days'};
  const header = renderToStaticMarkup(createElement(DossierHeader, {job}));
  assert.match(header, /91<sup>%/);
  assert.doesNotMatch(header, /111/);
  assert.match(header, /\+20 points/);
});

test('review shows gaps, prior dates, and the origin of an estimated annual range', () => {
  const job = {company: 'Studio', title: 'Analyst', location: 'Chicago, IL', url: 'https://example.org/job',
    overall: 27, previous_listing:'2026-06-01', pay_estimate:{range:'$90,000–$120,000', employers:['A','B','C']},
    required_skills:[{label:'SQL', status:'gap' as const, evidence:'SQL required', reason:'No matching profile evidence.'}]};
  const header = renderToStaticMarkup(createElement(DossierHeader, {job}));
  assert.match(header, /No profile evidence for SQL/);
  assert.match(header, /2026-06-01/);
  assert.match(header, /Estimate.*\$90,000–\$120,000/);
  assert.match(header, /A, B, C/);
});

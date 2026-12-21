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

import assert from 'node:assert/strict';
import test from 'node:test';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {DossierHeader} from '../../app/apply/dossier';

test('a role without a site level still shows its stated experience range', () => {
  const job = {company: 'Studio', title: 'Engineer', location: 'Remote', url: 'https://example.org/job',
    posting_level: {level: 'Unknown', evidence: '2–5 years required', people_manager: false}};
  const header = renderToStaticMarkup(createElement(DossierHeader, {job}));
  assert.match(header, /2–5 years required/);
  assert.doesNotMatch(header, /Level unknown/);
});

import assert from 'node:assert/strict';
import test from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { applyEvents, emptyProgress, lines, routeTotals, zero } from '../../app/finder/progress';
import { JobCard } from '../../app/finder/job-card';
import { opening } from '../fixtures/finder';

test('criteria keep commas in titles and location names', () => {
  assert.deepEqual(lines('Chicago, IL\r\n\n Denver '), ['Chicago, IL','Denver']);
});

test('search steps and latest decision survive incremental and overlapping polls', () => {
  const first = emptyProgress();
  const route = 'lever_site_search';
  assert.equal(first.stage, 'Rewrite titles');
  const search = applyEvents(first, [{ id: 1, kind: 'rewrite', titles: ['Engineer'], cost_usd: .01 }]);
  assert.equal(search.stage, 'Searching');
  const branch = { route, title_variant: 'Engineer' };
  const counts = { ...zero(), jobs_found: 4, good_saved: 1, llm_usd: .02 };
  const event = { ...branch, id: 2, kind: 'save', company: 'Sample Co', job_title: 'Product Engineer', progress: counts };
  const view = applyEvents(search,[event,event]);
  assert.equal(view.latest, 'Lever · Engineer — saved Sample Co, Product Engineer');
  assert.equal(routeTotals(view,[route]).routes[route].good_saved,1);
  assert.equal(routeTotals(view,[route]).overall.llm_usd,.03);
  const ranking = applyEvents(view,[{id: 3,kind: 'rank_started'}]);
  assert.equal(ranking.stage, 'Ranking');
  const final = applyEvents(ranking,[{id: 4,kind: 'summary',routes: {[route]:counts},overall:counts}]);
  assert.equal(final.stage,'Done');
  assert.equal(final.cursor,4);
  assert.deepEqual(routeTotals(final,[route]).overall,counts);
});

test('Paper result card counts only supported criteria and distinguishes unknown evidence', () => {
  const render = (job: typeof opening) => renderToStaticMarkup(createElement(JobCard,
    { job, counter: '1 of 2', busy: false, error: '', onDecide() {} }));
  const html = render(opening);
  for (const text of ['Fit 86','1 of 3','rv-unknown','rv-miss','SQL · Only listed as optional.',
    'Posted Nov 8', '$165–185k','aria-keyshortcuts="Y"','aria-keyshortcuts="S"','1 of 2']) assert.ok(html.includes(text));
  const old = render({ ...opening, criteria_checks: [], mismatch_flag: null, salary: null });
  assert.ok(old.includes('no recorded checklist'));
  assert.ok(!old.includes('rv-flag') && !old.includes('$165'));
});

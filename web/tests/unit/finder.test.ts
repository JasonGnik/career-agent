import assert from 'node:assert/strict';
import test from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { applyEvents, emptyProgress, lines, routeTotals, zero } from '../../app/finder/progress';
import { RunProgress } from '../../app/finder/run-progress';
import { JobCard } from '../../app/finder/job-card';
import { criteria, opening, profile } from '../fixtures/finder';
import { CriteriaForm } from '../../app/finder/criteria-form';
import { RunOutcome } from '../../app/finder/run-outcome';

test('criteria keep commas in titles and location names', () => {
  assert.deepEqual(lines('Chicago, IL\r\n\n Denver '), ['Chicago, IL','Denver']);
});

test('search steps and latest decision survive incremental and overlapping polls', () => {
  const first = emptyProgress();
  const route = 'greenhouse_site_search';
  assert.equal(first.stage, 'Rewrite titles');
  const search = applyEvents(first, [{ id: 1, kind: 'rewrite', titles: ['Engineer'], cost_usd: .01 }]);
  assert.equal(search.stage, 'Searching');
  const branch = { route, title_variant: 'Engineer' };
  const counts = { ...zero(), jobs_found: 4, good_saved: 1, llm_usd: .02 };
  const event = { ...branch, id: 2, kind: 'save', company: 'Sample Co', job_title: 'Product Engineer', progress: counts };
  const view = applyEvents(search,[event,event]);
  assert.equal(view.latest, 'Greenhouse · Engineer — saved Sample Co, Product Engineer');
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

test('route details distinguish feed scans, title matches and unreadable judgments', () => {
  const route = 'greenhouse_site_search';
  const run = { id: 'r', status: 'running' as const, message: '', target_count: 2, routes: [route] };
  const view = applyEvents(emptyProgress(), [{ id: 1, kind: 'judge_invalid', stop_reason: 'max_tokens',
    reason: 'Output limit reached', route, title_variant: 'Engineer', job_title: 'Solutions Engineer', company: 'Acme',
    progress: { ...zero(), scanned: 340, jobs_found: 6, judge_invalid: 1, judged: 1 } }]);
  const totals = routeTotals(view, [route]);
  assert.equal(totals.overall.scanned, 340);
  assert.equal(totals.routes[route].judge_invalid, 1);
  const html = renderToStaticMarkup(createElement(RunProgress, { run, view, error: '' }));
  for (const text of ['Scanned', 'Found', 'Invalid', '<td>340</td><td>6</td>', 'unreadable fit judgment for Acme'])
    assert.ok(html.includes(text), text);
});

test('criteria lists start at their content height with two- and six-row limits', () => {
  const html = renderToStaticMarkup(createElement(CriteriaForm, {
    criteria: { ...criteria, target_roles: ['a','b','c','d'], seed_titles: Array(9).fill('title') },
    profile, onImport: async () => {}, status: { live_enabled: true, ready: true, message: '', run_cap_usd: 1 }, busy: false, error: '', onFind() {},
  }));
  for (const [name, rows] of [['target_roles',4], ['seed_titles',6], ['locations',2]]) {
    assert.ok(html.includes('name="' + name + '" rows="' + rows + '"'));
  }
});

test('finished card shows settled totals and the two leading reasons for zero saves', () => {
  const run = { id: 'r', status: 'partial' as const, target_count: 5, routes: [],
    message: '2 of 182 employer feeds could not be read.',
    outcome: { scanned: 12941, judged: 63, saved: 0, cost_usd: .633, feeds: 182, failed_feeds: 2,
      top_reasons: ['title', 'location'] } };
  const text = renderToStaticMarkup(createElement(RunOutcome, { run })).replace(/<[^>]+>/g, '');
  assert.ok(text.includes('Scanned 12,941 jobs · 63 judged · 0 saved · $0.63'));
  assert.ok(text.includes(run.message) && text.includes('title, location'));
  const saved = renderToStaticMarkup(createElement(RunOutcome, { run: { ...run, outcome: { ...run.outcome, saved: 1 } } }));
  assert.ok(!saved.includes('passed over'));
});

test('a historical route is ignored in current chips and preserved in historical totals', () => {
  const counts = { ...zero(), good_saved: 2 };
  const view = applyEvents(emptyProgress(), [{id: 1, route: 'retired', kind: 'save', title_variant: 'Engineer', progress: counts}]);
  assert.deepEqual(Object.keys(routeTotals(view, ['retired']).routes), []);
  const done = applyEvents(view, [{id: 2, kind: 'summary', overall: counts, routes: {retired: counts}}]);
  assert.equal(routeTotals(done, []).overall.good_saved, 2);
  assert.deepEqual(routeTotals(done, []).routes, {});
});

test('every saved setting has a control and an empty profile or incomplete criteria blocks search', () => {
  const props = { criteria, profile, status: {live_enabled: true, ready: true, message: '', run_cap_usd: 1},
    busy: false, error: '', onImport: async () => {}, onFind() {} };
  const render = (overrides: Partial<typeof props>) => renderToStaticMarkup(createElement(CriteriaForm, { ...props, ...overrides }));
  const card = render({});
  for (const key of Object.keys(criteria)) assert.ok(card.includes('name="' + key + '"'), key);
  assert.match(card, /Facts used by the fit judge \(1\)/);
  assert.match(card, /resume\.txt/);
  for (const [html, message] of [
    [render({profile: {...profile, facts: []}}), 'Upload your resume first. The fit judge needs it.'],
    [render({criteria: {...criteria, target_roles: []}}), 'Add at least one target role and a location or remote.'],
    [render({criteria: {...criteria, locations: [], remote_ok: false}}), 'Add at least one target role and a location or remote.'],
    [render({criteria: {...criteria, target_count: 0}}), 'Enter a target job count greater than zero.'],
  ]) {
    assert.ok(html.includes(message));
    assert.match(html, /type="submit" disabled=""/);
  }
});

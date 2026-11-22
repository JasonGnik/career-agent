import assert from 'node:assert/strict';
import test from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import type { FinderEvent, FinderRun } from '../../app/types';
import { applyEvents, displayState, emptyProgress, lines, routeTotals, zero } from '../../app/finder/progress';
import { RunGraph } from '../../app/finder/run-graph';

test('criteria preserve commas inside a title or location', () => {
  assert.deepEqual(lines(' Chicago, IL\r\n\nRemote · US '), ['Chicago, IL', 'Remote · US']);
  assert.deepEqual(lines(null), []);
});

test('graph follows recorded stages, branch pauses and terminal reasons', () => {
  const routes = ['lever_site_search', 'ashby_site_search'];
  const branch = { route: routes[0], title_variant: 'Analyst', progress: zero() };
  const key = JSON.stringify([branch.route, branch.title_variant]);
  const initial = emptyProgress();
  const rewriting = applyEvents(initial, [{ id: 1, kind: 'rewrite_started' }], routes);
  assert.deepEqual([initial.rewrite.state, rewriting.rewrite.state], ['pending', 'active']);
  let view = applyEvents(rewriting, [{ id: 2, kind: 'rewrite', titles: ['Analyst', 'Lead Analyst'] }], routes);
  assert.equal(view.rewrite.state, 'done');
  assert.deepEqual(view.titles, ['Analyst', 'Lead Analyst']);
  assert.equal(Object.values(view.branches).filter(b => b.node.state === 'pending').length, 4);
  function next(event: Omit<FinderEvent, 'id'>) {
    view = applyEvents(view, [{ ...event, id: view.cursor + 1 }], routes);
    return view.branches[key].node;
  }
  assert.equal(next({ kind: 'branch_start', ...branch }).state, 'active');
  branch.progress = { ...branch.progress, jobs_found: 2, judged: 1, good_saved: 1 };
  assert.equal(next({ kind: 'save', ...branch }).state, 'active');
  assert.equal(next({ kind: 'branch_wait', ...branch }).state, 'waiting');
  assert.equal(view.branches[key].counts.good_saved, 1);
  const run: FinderRun = { id: 'demo', dry_run: true, status: 'running', message: 'Searching', target_count: 4, routes };
  const html = renderToStaticMarkup(createElement(RunGraph, { run, progress: view }));
  assert.match(html, /data-state="waiting"[^>]*aria-label="Analyst · Lever".*?Share met<\/span>/);
  assert.deepEqual(displayState(view.branches[key].node, { ...run, status: 'interrupted', message: 'Worker stopped' }),
    { state: 'stopped', reason: 'Worker stopped' });
  assert.equal(next({ kind: 'branch_resume', ...branch }).state, 'active');
  assert.deepEqual(next({ kind: 'branch_stop', ...branch, reason: 'supply_exhausted' }),
    { state: 'stopped', reason: 'supply_exhausted' });
  const other = { ...branch, route: routes[1] };
  next({ kind: 'branch_error', ...other, error_type: 'RuntimeError' });
  next({ kind: 'branch_stop', ...other, reason: 'failed' });
  assert.deepEqual(view.branches[JSON.stringify([other.route, other.title_variant])].node,
    { state: 'failed', reason: 'RuntimeError' });
  next({ kind: 'rank_started' });
  assert.equal(view.rank.state, 'active');
  next({ kind: 'rank', ranked_count: 7 });
  assert.equal(view.rankedCount, 7);
  assert.equal(view.backlog.state, 'active');
  next({ kind: 'summary', routes: {}, overall: zero() });
  assert.deepEqual([view.rank.state, view.backlog.state], ['done', 'done']);
});

test('interruption and spending stops explain stages left unfinished', () => {
  const run: FinderRun = { id: '1', status: 'interrupted', message: 'Worker stopped', dry_run: true,
    target_count: 1, routes: [] };
  const progress = applyEvents(emptyProgress(), [{ id: 1, kind: 'rewrite_started' }], []);
  assert.deepEqual(displayState(progress.rewrite, run), { state: 'stopped', reason: run.message });
  assert.equal(displayState(progress.rewrite, { ...run, status: 'failed' }).state, 'failed');
  const stopped = applyEvents(progress, [{ id: 2, kind: 'budget_stop', reason: 'Spending cap reached' }], []);
  assert.deepEqual(stopped.rewrite, { state: 'stopped', reason: 'Spending cap reached' });
  assert.deepEqual(displayState(stopped.rewrite, run), stopped.rewrite);
});

test('rendered graph groups all route-title pairs and links the ranked result to the backlog', () => {
  const routes = ['ashby_site_search', 'lever_site_search'];
  const run: FinderRun = { id: 'graph', dry_run: true, status: 'completed', message: 'target reached',
    routes, target_count: 2, target_roles: ['Data Analyst'] };
  const progress = applyEvents(emptyProgress(), [
    { id: 1, kind: 'rewrite', titles: ['Analyst', 'Reporting Analyst'] },
    { id: 2, kind: 'rank', ranked_count: 2 },
    { id: 3, kind: 'summary', overall: zero(), routes: {} },
  ], routes);
  const html = renderToStaticMarkup(createElement(RunGraph, { run, progress }));
  assert.equal((html.match(/class="flow-branch"/g) ?? []).length, 4);
  assert.equal((html.match(/class="flow-junction"/g) ?? []).length, 2);
  for (const label of ['Criteria', 'Query rewrite', 'Ashby branches', 'Lever branches', 'Rank', 'Backlog'])
    assert.ok(html.includes('aria-label="' + label + '"'));
  assert.ok(html.includes('href="#finder-backlog"'));
  assert.ok(html.includes('<strong>2</strong> jobs ranked'));
});

test('ticker preserves job identity and decisions across overlapping pages and keeps the latest 50', () => {
  const identity = { route: 'lever_site_search', title_variant: 'Analyst', company: 'Example Co', job_title: 'Data Analyst' };
  const routes = [identity.route];
  const first = Array.from({ length: 52 }, (_, i) => ({ ...identity, kind: 'found', id: i + 1 }));
  const previous = applyEvents(emptyProgress(), first, routes);
  const view = applyEvents(previous, [first[51],
    { id: 53, kind: 'filter_reject', ...identity, reason: 'requires 8 years (maximum 4)' },
    { id: 54, kind: 'dedupe_skip', ...identity, reason: 'company already in backlog' },
    { id: 55, kind: 'judge_started', ...identity },
    { id: 56, kind: 'judge', ...identity, tier: 'stretch', score: 68 },
    { id: 57, kind: 'save', ...identity, job_id: 99, position: 3 },
  ], routes);
  assert.equal(previous.activity[0].id, 52);
  assert.equal(view.activity.length, 50);
  assert.deepEqual(view.activity.slice(0, 5).map(line => line.action), ['Saved #3', 'Judged stretch 68/100',
    'Duplicate · company already in backlog', 'Rejected · requires 8 years (maximum 4)', 'Found']);
  assert.equal(new Set(view.activity.map(line => line.id)).size, 50);
  assert.deepEqual(view.activity[0], { id: 57, route: identity.route, variant: identity.title_variant,
    company: identity.company, jobTitle: identity.job_title, action: 'Saved #3', kind: 'save' });
  assert.equal(applyEvents(view, [], routes), view);
});

test('progress uses the latest snapshot per title and route and counts the rewrite once', () => {
  const routes = ['ashby_site_search', 'lever_site_search', 'mygreenhouse'];
  let progress = applyEvents(emptyProgress(), [
    { id: 1, kind: 'source_disabled', route: 'mygreenhouse', reason: 'disabled' },
    { id: 2, kind: 'rewrite', titles: ['Analyst', 'Associate'], cost_usd: .025 },
  ], routes);
  assert.equal(Object.keys(progress.branches).length, 4);
  const branch = { route: routes[0], title_variant: 'Analyst' };
  const first = { id: 3, kind: 'search', ...branch, progress: { ...zero(), search_usd: .008 } };
  progress = applyEvents(progress, [first], routes);
  const next = { ...zero(), jobs_found: 4, filter_rejects: 1, dedupe_skips: 1, judged: 2, judged_fit: 1,
    good_saved: 1, search_usd: .008, llm_usd: .03 };
  progress = applyEvents(progress, [first, { id: 4, kind: 'branch_stop', ...branch, reason: 'target_reached', progress: next }], routes);
  const counts = routeTotals(progress, routes);
  assert.deepEqual(counts.routes[routes[0]], next);
  assert.equal(counts.overall.jobs_found, 4);
  assert.equal(counts.overall.llm_usd, .055);
  assert.equal(counts.overall.search_usd, .008);
  assert.equal(progress.cursor, 4);
  const actual = { ...next, held_usd: .1 };
  const final = applyEvents(progress, [{ id: 5, kind: 'summary', routes: { [routes[0]]: actual }, overall: actual }], routes);
  assert.equal(routeTotals(final, routes).overall.held_usd, .1);
});

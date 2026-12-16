import assert from 'node:assert/strict';
import test from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { applyEvents, emptyProgress, routeTotals, zero } from '../../app/finder/progress';
import { RunProgress, SearchSummary } from '../../app/finder/run-progress';
import { JobCard } from '../../app/finder/job-card';
import { criteria, opening, profile, options } from '../fixtures/finder';
import { CriteriaForm } from '../../app/finder/criteria-form';
import { RunOutcome } from '../../app/finder/run-outcome';

import { addRole, removeRole, resetRoles, selectionWarning, suggestions, toggle } from '../../app/finder/selections';

test('chip selection and autocomplete preserve custom names and suppress duplicate selections', () => {
  assert.deepEqual(toggle(['Chicago, IL'], 'chicago, il'), []);
  assert.deepEqual(toggle([], 'Chicago, IL'), ['Chicago, IL']);
  assert.deepEqual(suggestions(['Deployment Engineer', 'Engineer'], ['Deployment Engineer'], 'engineer'),
    [{value: 'Engineer', custom: false}]);
  assert.deepEqual(suggestions([], [], ' Field Analyst '), [{value: 'Field Analyst', custom: true}]);
  assert.deepEqual(suggestions([], ['Field Analyst'], 'field analyst'), []);
});

test('role library distinguishes deselection, removal, adding a custom role and restoring presets', () => {
  const presets = Object.keys(options.roles);
  const removed = removeRole(criteria, 'Forward Deployed Engineer');
  assert.deepEqual(removed.role_list, ['Data Analyst']);
  assert.deepEqual(removed.role_categories, []);
  const custom = addRole(removed, 'Data Mapper', presets);
  assert.deepEqual(custom.role_list, ['Data Analyst', 'Data Mapper']);
  assert.deepEqual(custom.custom_roles, ['Data Mapper']);
  assert.equal(addRole(custom, 'data mapper', presets), custom);
  const unchecked = {...custom, custom_roles: toggle(custom.custom_roles, 'Data Mapper')};
  assert.deepEqual(unchecked.role_list, custom.role_list);
  assert.deepEqual(unchecked.custom_roles, []);
  assert.deepEqual(addRole(unchecked, 'Data Mapper', presets), custom);
  assert.deepEqual(removeRole(custom, 'data mapper'), removed);
  assert.deepEqual(addRole(custom, 'Forward Deployed Engineer', presets).role_categories, ['Forward Deployed Engineer']);
  assert.deepEqual(resetRoles(custom, presets), {...criteria, role_categories: []});
});

test('search steps and latest decision survive incremental and overlapping polls', () => {
  const first = emptyProgress();
  const route = 'freehire_search';
  assert.equal(first.stage, 'Starting');
  const search = applyEvents(first, [{ id: 1, kind: 'rewrite', titles: ['Engineer'], cost_usd: .01 }]);
  assert.equal(search.stage, 'Searching');
  const branch = { route, title_variant: 'Engineer' };
  const counts = { ...zero(), jobs_found: 4, good_saved: 1, llm_usd: .02 };
  const event = { ...branch, id: 2, kind: 'save', company: 'Sample Co', job_title: 'Product Engineer', progress: counts };
  const view = applyEvents(search,[event,event]);
  assert.equal(view.latest, 'Freehire · Engineer — saved Sample Co, Product Engineer');
  assert.equal(routeTotals(view,[route]).routes[route].good_saved,1);
  assert.equal(routeTotals(view,[route]).overall.llm_usd,.03);
  const ranking = applyEvents(view,[{id: 3,kind: 'rank_started'}]);
  assert.equal(ranking.stage, 'Ranking');
  const final = applyEvents(ranking,[{id: 4,kind: 'summary',routes: {[route]:counts},overall:counts}]);
  assert.equal(final.stage,'Done');
  assert.equal(final.cursor,4);
  assert.deepEqual(routeTotals(final,[route]).overall,counts);
});

test('deferred listings count toward later tiers only once verified', () => {
  const route = 'freehire_search';
  const first = {route, title_variant:'Engineer · Tier 1'};
  const second = {route, title_variant:'Engineer · Tier 2'};
  const view = applyEvents(emptyProgress(), [
    {...first, id:1, kind:'found', company:'Unverified', job_title:'Engineer'},
    {...first, id:2, kind:'branch_stop', progress:{...zero(), jobs_found:2}},
  ]);
  assert.doesNotMatch(view.latest, /Unverified/);
  assert.equal(routeTotals(view, [route]).overall.good_saved, 0);
  const next = applyEvents(view, [
    {...first, id:3, kind:'save', progress:{...zero(), jobs_found:2, good_saved:1}},
    {...second, id:4, kind:'save', progress:{...zero(), jobs_found:4, good_saved:2}},
  ]);
  assert.equal(routeTotals(next, [route]).overall.good_saved, 3);
});

test('Paper result card counts only supported criteria and distinguishes unknown evidence', () => {
  const render = (job: typeof opening) => renderToStaticMarkup(createElement(JobCard,
    { job, counter: '1 of 2', busy: false, error: '', onDecide() {} }));
  const html = render(opening);
  assert.match(html, /Level unknown/);
  assert.match(render({...opening, company_history_tags:['You’ve applied to this company 2 times']}), /You’ve applied to this company 2 times/);
  assert.match(render({...opening, posting_level: {level: 'Mid-Senior', evidence: '5-7 years required', people_manager: false}}),
    /Mid-Senior · 5-7 years required/);
  for (const text of ['Overall 82/100', 'Strong Fit', 'Career alignment', 'Technical skills', 'Experience', 'Behavioral / culture',
    'Eligibility unverified', 'Strengths', 'Gaps', ...opening.strengths, ...opening.gaps,'1 of 3','rv-unknown','rv-miss','SQL · Only listed as optional.',
    'Posted Nov 8', '$165–185k','aria-keyshortcuts="Y"','aria-keyshortcuts="S"','1 of 2']) assert.ok(html.includes(text));
  assert.match(render({...opening, company_token: opening.company}), /Employer listed by board identifier/);
  const old = render({ ...opening, criteria_checks: [], mismatch_flag: null, salary: null, scores: null, overall: null, eligibility_unverified: null });
  assert.ok(old.includes('no recorded checklist'));
  assert.ok(old.includes('Unscored'));
  assert.ok(!old.includes('rv-flag') && !old.includes('$165'));
});

test('route details distinguish feed scans, title matches and unreadable judgments', () => {
  const route = 'freehire_search';
  const run = { id: 'r', status: 'running' as const, message: '', target_count: 2, routes: [route] };
  const view = applyEvents(emptyProgress(), [{ id: 1, kind: 'judge_invalid', stop_reason: 'max_tokens',
    reason: 'Output limit reached', route, title_variant: 'Engineer', job_title: 'Solutions Engineer', company: 'Acme',
    progress: { ...zero(), scanned: 340, jobs_found: 6, judge_invalid: 1, judged: 1 } }]);
  const totals = routeTotals(view, [route]);
  assert.equal(totals.overall.scanned, 340);
  assert.equal(totals.routes[route].judge_invalid, 1);
  assert.deepEqual(view.reasons, {});
  const html = renderToStaticMarkup(createElement(RunProgress, { run, view }));
  for (const text of ['Scanned', 'Listings', 'Judged', 'Invalid', '<td>340</td><td>6</td>', 'unreadable judgment'])
    assert.ok(html.includes(text), text);
});

test('finished card shows settled totals and the two leading reasons for zero saves', () => {
  const run = { id: 'r', status: 'partial' as const, target_count: 5, routes: [],
    message: '2 of 182 employer feeds could not be read.',
    outcome: { scanned: 12941, judged: 63, saved: 0, cost_usd: .633, feeds: 182, failed_feeds: 2,
      top_reasons: ['title', 'location'] } };
  const text = renderToStaticMarkup(createElement(SearchSummary, { run, view: emptyProgress() })).replace(/<[^>]+>/g, '');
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

test('search criteria links to Apply with a compact count and hides run details by default', () => {
  const run = { id: 'r', status: 'completed' as const, target_count: 5, routes: [], message: '',
    preparation: {found: 104, picked: 100},
    outcome: { scanned: 6, judged: 4, saved: 1, cost_usd: .12, feeds: 1, failed_feeds: 0, top_reasons: [] } };
  const html = renderToStaticMarkup(createElement(SearchSummary, {run, view: emptyProgress()}));
  assert.match(html, /Last search · 1 job saved · 104 found across searches · 100 picked for preparation/);
  assert.match(html, /href="\/apply">Review jobs/);
  assert.doesNotMatch(html, /<details open|<button|<article/);
});

test('structured controls show the current selections and enforce profile, role, workplace and route gates', () => {
  const props = { criteria, options, profile, status: {live_enabled: true, ready: true, message: '', run_cap_usd: 1},
    busy: false, error: '', onImport: async () => {}, onFind() {} };
  const card = renderToStaticMarkup(createElement(CriteriaForm, props));
  assert.match(card, /aria-pressed="true">Forward Deployed Engineer/);
  assert.match(card, /Profile facts/);
  for (const label of ['Target roles', 'Job families', 'Locations', 'Workplace', 'Site levels', 'Pay and age', 'Exclusions', 'Ranking'])
    assert.ok(card.includes('aria-label="' + label + '"'));
  for (const text of ['Remove Forward Deployed Engineer', 'Remove Data Analyst', 'Remove Chicago, IL', 'Reset roles', 'Posted within'])
    assert.ok(card.includes(text), text);
  assert.doesNotMatch(card, /Max jobs to score|fit judge|title term/);
  assert.equal(selectionWarning(criteria, false), 'Upload your resume first.');
  const rules = criteria.rule_profile;
  const noRoles = {...criteria, role_categories: []};
  assert.match(selectionWarning(noRoles, true), /target role/);
  assert.equal(selectionWarning({...noRoles, rule_profile: {...rules, families: {...rules.families, nearby: ['sales_engineer']}}}, true), '');
  assert.match(selectionWarning({...criteria, rule_profile: {...rules, locations: {tiers:[['remote_us']]}, work_modes: ['hybrid']}}, true), /location/);
  assert.equal(selectionWarning({...noRoles, custom_roles: ['Mapper']}, true), '');
  assert.equal(selectionWarning({...criteria, routes: []}, true), 'Select at least one search route.');
});

test('public route chips, branch snapshots, and skip text reflect actual evidence', () => {
  const branch = {route: 'freehire_search', title_variant: 'Integration Lead'};
  const progress = {...zero(), jobs_found: 9, judged: 2, good_saved: 1};
  const run = {id: 'r', status: 'running' as const, message: '', target_count: 10, routes: criteria.routes};
  assert.ok(run.routes.includes('freehire_search') && !run.routes.includes('linkedin_guest_search'));
  const view = applyEvents(emptyProgress(), [
    {...branch, id: 1, kind: 'branch_start'}, {...branch, id: 2, kind: 'judge_started', progress},
    {...branch, id: 3, kind: 'dedupe_skip', company: 'Example', reason: 'already considered in this run', progress},
  ]);
  assert.match(view.latest, /already considered in this run/);
  assert.doesNotMatch(view.latest, /duplicate|applied/i);
  const html = renderToStaticMarkup(createElement(RunProgress, {run, view}));
  for (const text of ['Recent search branches', 'Freehire · Integration Lead', '9 listings · 2 judged · 1 saved',
    'Reasons jobs were passed over']) assert.ok(html.includes(text), text);
  const stopped = applyEvents(view, [{...branch, id: 4, kind: 'branch_error', error_type: 'TimeoutError'},
    {...branch, id: 5, kind: 'found', progress}]);
  assert.match(Object.values(stopped.branches)[0].status, /stopped · TimeoutError/);
});

test('a positive result still explains which titles and locations were passed over', () => {
  const outcome = {scanned: 30982, title_matched: 6, judged: 1, saved: 1, cost_usd: .29, feeds: 1, failed_feeds: 0,
    top_reasons: ['title outside selected roles'], reason_counts: {'title outside selected roles': 30976}};
  const run = {id:'r', status:'completed' as const, routes:criteria.routes, target_count:10, message:'', outcome};
  const text = renderToStaticMarkup(createElement(RunOutcome, {run})).replace(/<[^>]+>/g,'');
  assert.match(text, /6 listings · 1 judged · 1 saved/);
  assert.match(text, /title outside selected roles \(30,976\)/);
  const card = renderToStaticMarkup(createElement(JobCard, {job: {...opening, posting_flag: true},
    counter:'1 of 1', busy:false, error:'', onDecide() {}}));
  assert.match(card, /This posting contains unusual instructions/);
});


test('label mode hides Finder scores and uses a No shortcut', () => {
  const html = renderToStaticMarkup(createElement(JobCard, {
    job: opening, counter: '1 of 2', busy: false, error: '', onDecide() {}, mode: 'label',
  }));
  for (const text of ['Overall 82/100', 'Strong Fit', 'Career alignment', 'Technical skills',
                      'Model assessment', 'Deploy software with clinic customers.', 'Matches your criteria']) {
    assert.equal(html.includes(text), false, text);
  }
  assert.match(html, />No <kbd[^>]*>N<\/kbd></);
  assert.doesNotMatch(html, />Skip /);
  assert.match(html, /Forward Deployed Engineer/);
  assert.match(html, /Sample Co/);
});

test('label mode shows a posting snapshot instead of a clipped description', () => {
  const description = 'A very long posting that would previously render as one clipped line. '.repeat(8);
  const html = renderToStaticMarkup(createElement(JobCard, {
    job: {
      ...opening,
      description,
      snapshot: {
        pay: '$88,200–$141,120 per year',
        pay_note: null,
        experience: 'At least 2 years',
        duties: ['Guide merchants through onboarding.', 'Partner with product and engineering.'],
        required: ['Python and SQL.', 'Customer-facing implementation work.'],
        preferred: ['Grocery or retail experience.'],
        education: "Bachelor's degree in Computer Science",
      },
    },
    counter: '1 of 2', busy: false, error: '', onDecide() {}, mode: 'label',
  }));
  for (const text of ['Pay', '$88,200–$141,120 per year', 'Experience required', 'At least 2 years',
                      'What the job does', 'Guide merchants through onboarding.',
                      'Requirements', 'Python and SQL.', 'Preferred', 'Grocery or retail experience.',
                      'Education', 'Yes records a label. It does not start an application.']) {
    assert.ok(html.includes(text), text);
  }
  assert.match(html, /Bachelor.+s degree in Computer Science/);
  assert.equal(html.includes(description), false);
  assert.equal(html.includes('Overall 82/100'), false);
  assert.match(html, /label-snapshot/);
  assert.doesNotMatch(html, /class="rv-why"/);
});

import type { FinderCounts, FinderEvent, FinderRun } from '../types';
import { levelLabel } from '../posting-level';

export const routes: Record<string, string> = {
  freehire_search: 'Freehire', linkedin_guest_search: 'LinkedIn guest',
  ats_board_seed: 'Startup ATS boards', public_boards: 'SmartRecruiters and Workable',
};
export const stages = ['Starting', 'Searching', 'Ranking', 'Done'] as const;
export type Stage = typeof stages[number];

export const active = (run: FinderRun) => run.status === 'queued' || run.status === 'running';
export function poolProgress(run: Pick<FinderRun, 'pool_count' | 'target_count'>) {
  return run.pool_count == null ? null : `${run.pool_count} of ${run.target_count} found`;
}
export function zero(): FinderCounts {
  return { scanned: 0, judge_invalid: 0, jobs_found: 0, dedupe_skips: 0, filter_rejects: 0, judged: 0, unique: 0, passed_filter: 0,
    good_saved: 0, llm_usd: 0, held_usd: 0 };
}
type Snapshot = { route: string; title: string; counts: FinderCounts; status: string; done: boolean; updated: number };
type Totals = { routes: Record<string, FinderCounts>; overall: FinderCounts };
export type Progress = {
  cursor: number; stage: Stage; latest: string; reasons: Record<string, number>; branches: Record<string, Snapshot>; rewriteCost: number; totals?: Totals;
};
export function emptyProgress(): Progress {
  return { cursor: 0, stage: 'Starting', latest: 'Starting your search…', reasons: {}, branches: {}, rewriteCost: 0 };
}

function activity(e: FinderEvent) {
  const branch = [routes[e.route || ''], e.title_variant].filter(Boolean).join(' · ');
  if (e.kind === 'dedupe_skip') return branch + ' — ' + (e.reason || 'already considered');
  if (e.kind === 'filter_reject') return branch + ' — ' + (e.reason || 'filtered');
  if (e.kind === 'found') return branch + ' — checking a listing';
  if (e.kind === 'judge_invalid') return branch + ' — unreadable judgment';
  if (e.kind === 'save') return branch + ' — saved ' + [e.company, e.job_title].filter(Boolean).join(', ')
    + (e.posting_level ? ' · ' + levelLabel(e.posting_level) : '');
  if (e.kind === 'search' || e.kind === 'branch_start') return branch + ' — searching';
  if (e.kind === 'feed_fetch') return branch + ' — reading employer listings';
  if (e.kind === 'unavailable') return 'Removed an unavailable posting.';
  if (e.kind === 'rewrite_started') return 'Preparing search terms.';
  if (e.kind === 'rewrite') return 'Searching ' + (e.titles?.length ?? 0) + ' titles.';
  if (e.kind === 'rank_started') return 'Ranking the backlog.';
  if (e.kind === 'rank') return (e.ranked_count ?? 0) + ' jobs ranked.';
}

function branchState(e: FinderEvent, prior?: Snapshot): Snapshot {
  const counts = e.progress ?? prior?.counts ?? zero();
  let status = 'searching', done = false;
  if (e.kind === 'branch_stop' || e.kind === 'branch_error') {
    done = true;
    const reason = (e.reason || e.error_type || '').replaceAll('_', ' ');
    status = (e.kind === 'branch_error' || ['failed', 'budget stop'].includes(reason) ? 'stopped' : 'done')
      + (reason ? ' · ' + reason : '');
  } else if (prior?.done) return {...prior, counts, updated:e.id};
  else if (e.kind === 'branch_start') status = 'starting';
  else if (e.kind === 'judge_started') status = 'judging';
  else if (e.kind === 'save') status = 'saved +' + counts.good_saved;
  else if (e.kind === 'feed_error') status = 'source unavailable';
  return {title: e.title_variant!, route: e.route!, counts, status, done, updated: e.id};
}

export function recentBranches(view: Progress) {
  return Object.values(view.branches).sort((a, b) => Number(a.done) - Number(b.done) || b.updated - a.updated).slice(0, 4);
}

export function applyEvents(previous: Progress, events: FinderEvent[]): Progress {
  const view = { ...previous, branches: { ...previous.branches }, reasons: {...previous.reasons} };
  for (const e of events) {
    if (e.id <= view.cursor) continue;
    view.cursor = e.id;
    if (e.route && !Object.hasOwn(routes, e.route)) continue;
    view.latest = activity(e) ?? view.latest;
    if (e.kind === 'rewrite') { view.stage = 'Searching'; view.rewriteCost = e.cost_usd ?? 0; }
    if (e.route && e.title_variant) {
      if (view.stage === 'Starting') view.stage = 'Searching';
      const key = JSON.stringify([e.route, e.title_variant]);
      view.branches[key] = branchState(e, view.branches[key]);
      let reason = '', n = 1;
      if (e.kind === 'feed_fetch') { reason = 'outside search terms'; n = (e.scanned ?? 0) - (e.title_matches ?? 0); }
      if (e.kind === 'filter_reject' || e.kind === 'dedupe_skip') reason = e.reason ?? 'unspecified reason';
      if (reason && n > 0) view.reasons[reason] = (view.reasons[reason] ?? 0) + n;
    }
    if (e.kind === 'rank_started' || e.kind === 'rank') view.stage = 'Ranking';
    if (e.kind === 'summary' && e.routes && e.overall) {
      view.totals = { routes: Object.fromEntries(Object.entries(e.routes).filter(([r]) => Object.hasOwn(routes, r))), overall: e.overall };
      view.stage = 'Done';
    }
  }
  return view;
}

export function routeTotals(view: Progress, enabled: string[]): Totals {
  if (view.totals) return view.totals;
  const sums = Object.fromEntries(enabled.filter(r => Object.hasOwn(routes, r)).map(route => [route, zero()]));
  const overall = zero();
  overall.llm_usd = view.rewriteCost;
  for (const { route, counts } of Object.values(view.branches)) {
    if (!sums[route]) continue;
    for (const key of Object.keys(overall) as (keyof FinderCounts)[]) {
      sums[route][key] += counts[key] ?? 0; overall[key] += counts[key] ?? 0;
    }
  }
  return { routes: sums, overall };
}

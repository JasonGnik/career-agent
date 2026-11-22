import type { FinderCounts, FinderEvent, FinderRun } from '../types';

export const routes: Record<string, string> = {
  greenhouse_site_search: 'Greenhouse', ashby_site_search: 'Ashby',
};
export const stages = ['Rewrite titles', 'Searching', 'Ranking', 'Done'] as const;
export type Stage = typeof stages[number];

export const active = (run: FinderRun) => run.status === 'queued' || run.status === 'running';
export const lines = (value: FormDataEntryValue | null) =>
  String(value ?? '').split(/\r?\n/).map(line => line.trim()).filter(Boolean);

export function zero(): FinderCounts {
  return { scanned: 0, judge_invalid: 0, jobs_found: 0, dedupe_skips: 0, filter_rejects: 0, judged: 0, unique: 0, passed_filter: 0,
    judged_fit: 0, judged_stretch: 0, good_saved: 0, llm_usd: 0, search_usd: 0, held_usd: 0 };
}
type Snapshot = { route: string; counts: FinderCounts };
type Totals = { routes: Record<string, FinderCounts>; overall: FinderCounts };
export type Progress = {
  cursor: number; stage: Stage; latest: string; branches: Record<string, Snapshot>; rewriteCost: number; totals?: Totals;
};
export function emptyProgress(): Progress {
  return { cursor: 0, stage: 'Rewrite titles', latest: 'Waiting for the worker.', branches: {}, rewriteCost: 0 };
}

function activity(e: FinderEvent) {
  const branch = [routes[e.route || ''], e.title_variant].filter(Boolean).join(' · ');
  const job = [e.company, e.job_title].filter(Boolean).join(', ');
  const action: Record<string, string> = { found: 'found', save: 'saved', dedupe_skip: 'duplicate',
    filter_reject: 'filtered', judge: e.tier ? 'judged ' + e.tier : 'unscored', judge_started: 'checking',
    judge_invalid: 'unreadable fit judgment for' };
  if (action[e.kind] && job) return branch + ' — ' + action[e.kind] + ' ' + job;
  if (e.kind === 'search' || e.kind === 'branch_start') return branch + ' — searching';
  if (e.kind === 'feed_fetch') return branch + ' — reading employer listings';
  if (e.kind === 'rewrite_started') return 'Rewriting search titles.';
  if (e.kind === 'rewrite') return 'Searching ' + (e.titles?.length ?? 0) + ' titles.';
  if (e.kind === 'rank_started') return 'Ranking the backlog.';
  if (e.kind === 'rank') return (e.ranked_count ?? 0) + ' jobs ranked.';
}

export function applyEvents(previous: Progress, events: FinderEvent[]): Progress {
  const view = { ...previous, branches: { ...previous.branches } };
  for (const e of events) {
    if (e.id <= view.cursor) continue;
    view.cursor = e.id;
    if (e.route && !Object.hasOwn(routes, e.route)) continue;
    view.latest = activity(e) ?? view.latest;
    if (e.kind === 'rewrite') { view.stage = 'Searching'; view.rewriteCost = e.cost_usd ?? 0; }
    if (e.route && e.title_variant && e.progress) {
      view.branches[JSON.stringify([e.route, e.title_variant])] = { route: e.route, counts: e.progress };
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

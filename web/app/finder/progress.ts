import type { FinderCounts, FinderEvent, FinderRun } from '../types';

export const sources: Record<string, string> = {
  greenhouse_site_search: 'Greenhouse', ashby_site_search: 'Ashby', lever_site_search: 'Lever',
  mygreenhouse: 'MyGreenhouse',
};

export function lines(value: FormDataEntryValue | null) {
  return String(value ?? '').split(/\r?\n/).map(line => line.trim()).filter(Boolean);
}

export function active(run: FinderRun | null) {
  return run?.status === 'queued' || run?.status === 'running';
}

export function zero(): FinderCounts {
  return { jobs_found: 0, dedupe_skips: 0, filter_rejects: 0, judged: 0, unique: 0, passed_filter: 0,
    judged_fit: 0, judged_stretch: 0, good_saved: 0, llm_usd: 0, search_usd: 0, held_usd: 0 };
}

export type NodeState = { state: 'pending' | 'active' | 'waiting' | 'done' | 'stopped' | 'failed'; reason?: string };
export type Branch = { title: string; route: string; node: NodeState; counts: FinderCounts };
type Activity = { id: number; route: string; variant: string; company: string; jobTitle: string; action: string; kind: string };
export type Progress = {
  cursor: number; titles: string[]; fallback: boolean; rewriteCost: number; branches: Record<string, Branch>;
  rewrite: NodeState; rank: NodeState; backlog: NodeState; rankedCount: number | null; activity: Activity[];
  disabled: Record<string, string>; errors: string[];
  totals?: { routes: Record<string, FinderCounts>; overall: FinderCounts };
};

export function emptyProgress(): Progress {
  return { cursor: 0, titles: [], fallback: false, rewriteCost: 0, branches: {}, disabled: {}, errors: [],
    rewrite: { state: 'pending' }, rank: { state: 'pending' }, backlog: { state: 'pending' }, rankedCount: null, activity: [] };
}

// A worker can stop between events. Completed stages keep their observed outcome.
export function displayState(node: NodeState, run: FinderRun): NodeState {
  if (active(run) || ['done', 'stopped', 'failed'].includes(node.state)) return node;
  return { state: run.status === 'failed' && node.state === 'active' ? 'failed' : 'stopped', reason: run.message };
}

function branchState(event: FinderEvent, previous?: NodeState): NodeState {
  if (event.kind === 'branch_wait') return { state: 'waiting' };
  if (event.kind === 'branch_error') return {
    state: event.error_type ? 'failed' : 'stopped', reason: event.reason ?? event.error_type,
  };
  if (event.kind === 'branch_stop') {
    if (previous?.state === 'failed' || previous?.state === 'stopped') return previous;
    return { state: 'stopped', reason: event.reason === 'failed' ? 'run failed' : event.reason };
  }
  return { state: 'active' };
}

function jobActivity(event: FinderEvent): Activity | null {
  if (!event.route || !event.title_variant || !event.company || !event.job_title) return null;
  let action: string;
  switch (event.kind) {
    case 'found': action = 'Found'; break;
    case 'filter_reject': action = ['Rejected', event.reason].filter(Boolean).join(' · '); break;
    case 'dedupe_skip': action = ['Duplicate', event.reason].filter(Boolean).join(' · '); break;
    case 'judge': action = event.tier ? `Judged ${event.tier} ${event.score}/100` : 'Invalid judge reply'; break;
    case 'save': action = event.position == null ? 'Saved' : `Saved #${event.position}`; break;
    default: return null;
  }
  return { id: event.id, route: event.route, variant: event.title_variant, company: event.company,
    jobTitle: event.job_title, action, kind: event.kind };
}

export function applyEvents(previous: Progress, events: FinderEvent[], routes: string[]): Progress {
  if (!events.length) return previous;
  const state = { ...previous, branches: { ...previous.branches }, disabled: { ...previous.disabled }, errors: [...previous.errors] };
  const activity: Activity[] = [];
  for (const event of events) {
    if (event.id <= state.cursor) continue;
    state.cursor = event.id;
    const line = jobActivity(event);
    if (line) activity.push(line);
    if (event.kind === 'source_disabled' && event.route) state.disabled[event.route] = event.reason || 'Disabled';
    if (event.kind === 'rewrite_started') state.rewrite = { state: 'active' };
    if (event.kind === 'rewrite') {
      state.rewrite = { state: 'done' };
      state.titles = event.titles ?? [];
      state.fallback = !!event.fallback;
      state.rewriteCost = event.cost_usd ?? 0;
      for (const title of state.titles) {
        for (const route of routes.filter(name => !state.disabled[name])) {
          state.branches[JSON.stringify([route, title])] = { title, route, node: { state: 'pending' }, counts: zero() };
        }
      }
    }
    if (event.progress && event.route && event.title_variant) {
      const key = JSON.stringify([event.route, event.title_variant]);
      state.branches[key] = { title: event.title_variant, route: event.route, counts: event.progress,
        node: branchState(event, state.branches[key]?.node) };
    }
    if (['branch_error', 'budget_stop', 'rewrite_error'].includes(event.kind)) {
      const reason = event.reason || event.error_type;
      const message = [event.route && sources[event.route], reason].filter(Boolean).join(' · ');
      if (message && !state.errors.includes(message)) state.errors.push(message);
      if (event.kind !== 'branch_error' && state.rewrite.state !== 'done') {
        state.rewrite = { state: event.kind === 'budget_stop' ? 'stopped' : 'failed', reason };
      }
    }
    if (event.kind === 'rank_started') state.rank = { state: 'active' };
    if (event.kind === 'rank') {
      state.rank = { state: 'done' };
      state.rankedCount = event.ranked_count ?? null;
      state.backlog = { state: 'active' };
    }
    if (event.kind === 'summary' && event.routes && event.overall) {
      state.totals = { routes: event.routes, overall: event.overall };
      if (state.rank.state === 'done') state.backlog = { state: 'done' };
      if (event.stop_reason === 'sources_disabled') state.rewrite = { state: 'stopped', reason: 'sources disabled' };
    }
  }
  if (activity.length) state.activity = [...activity.reverse(), ...previous.activity].slice(0, 50);
  return state;
}

export function routeTotals(progress: Progress, routes: string[]) {
  if (progress.totals) return progress.totals;
  const sums: Record<string, FinderCounts> = Object.fromEntries(routes.map(route => [route, zero()]));
  const overall = zero();
  overall.llm_usd = progress.rewriteCost;
  for (const branch of Object.values(progress.branches)) {
    for (const key of Object.keys(overall) as (keyof FinderCounts)[]) {
      sums[branch.route][key] += branch.counts[key];
      overall[key] += branch.counts[key];
    }
  }
  return { routes: sums, overall };
}

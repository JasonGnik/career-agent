'use client';
import { useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import type { AppState, Run, TraceEvent } from './types';

const usd = (value: number) => `$${value.toFixed(4)}`;
const label = (value: unknown) => typeof value === 'string' ? value.replaceAll('_', ' ') : '';
const category = (e: TraceEvent) => /error|stopped|blocked|truncated/.test(e.kind) ? 'Errors' : /tool_|search_|browser_|web_sources|filter_checks|posting_checks|candidate_rejected|submission_item_error/.test(e.kind) ? 'Tools' : /memory|retrieval|context|skill_loaded/.test(e.kind) ? 'Memory' : /model_|request_|usage|token_count/.test(e.kind) ? 'Model' : 'Run';

export function GoalProgress({ run }: { run?: Run }) {
  if (!run?.goal) return null;
  const g = run.goal;
  return <div className="goal-progress" aria-label="Discovery progress">
    <strong>{g.accepted_count} of {g.target_count} target jobs found</strong>
    <progress max={g.target_count} value={g.accepted_count} aria-label="Jobs found toward target" />
    <small>{run.stop_reason ? `Stop reason: ${label(run.stop_reason)}` : 'Discovery in progress'} · Remaining: {g.searches_remaining} searches, {g.read_batches_remaining} read batches, {g.decisions_remaining} model decisions</small>
    {g.browser_posting_reads_remaining !== undefined && <small>Browser allowance remaining: {g.browser_posting_reads_remaining} posting navigations. Cached evidence remains readable.</small>}
  </div>;
}

export function OpsMetrics({ events, run, usage }: { events: TraceEvent[]; run?: Run; usage: AppState['usage'] }) {
  const calls = events.filter(e => e.kind === 'usage' || e.kind === 'search_usage');
  const sum = (key: string) => calls.reduce((n, e) => n + Number(e.payload[key] || 0), 0);
  const starts = events.filter(e => ['request_started', 'search_request_started'].includes(e.kind));
  const browserActions = events.filter(e => e.kind === 'browser_request');
  const review = events.filter(e => e.kind === 'engineering_review').at(-1)?.payload;
  const configuration = events.filter(e => e.kind === 'harness_configuration').at(-1)?.payload;
  const requests = events.filter(e => e.kind === 'model_request');
  const actualModels = [...new Set(requests.map(e => String(e.payload.model || 'unknown')))];
  return <>
    <GoalProgress run={run} />
    {(configuration || actualModels.length > 0) && <section className="panel"><h2>Harness used in this run</h2><p>{actualModels.length ? actualModels.join(' · ') : String(configuration?.model || 'No model request recorded')}</p>{configuration && <p className="muted">{String(configuration.version)} · {String(configuration.prompt_path)}</p>}<details><summary>Recorded configuration and request tools</summary><pre>{JSON.stringify({configuration, calls:requests.map(e=>({call_id:e.payload.call_id,stage:e.payload.stage,model:e.payload.model,tools:Array.isArray(e.payload.tools)?e.payload.tools.map((t:{name?:string})=>t.name):[]}))},null,2)}</pre></details></section>}

    {review && <section className="panel"><h2>Engineering review</h2><p className="muted">Independent coding-agent review of this saved run · separate from runtime validation</p><p><strong>{label(review.result)}</strong>{typeof review.score === 'number' && typeof review.out_of === 'number' ? ` · ${review.score}/${review.out_of}` : ''}</p>{typeof review.findings === 'string' && <p>{review.findings}</p>}{typeof review.limitations === 'string' && <p className="muted">{review.limitations}</p>}</section>}
    {run?.discovery_funnel && <section className="panel"><h2>Discovery funnel</h2><p>{Object.entries(run.discovery_funnel).map(([key, value]) => `${value} ${key.replaceAll('_', ' ')}`).join(' · ')}</p>{!!run.rejections?.length && <details><summary>Why candidates were excluded ({run.rejections.length})</summary>{run.rejections.map((item, i) => <div key={i} className="filter-check"><strong>{item.title || item.source_id}</strong><p>{item.reason}</p><small>{item.origin.replaceAll('_', ' ')}</small>{item.url && <a href={item.url} target="_blank" rel="noreferrer">Inspect source</a>}</div>)}</details>}{!!run.deferred?.length && <details><summary>Needs review ({run.deferred.length})</summary>{run.deferred.map((item, i) => <div key={i} className="filter-check"><strong>{item.title || item.source_id}</strong>{typeof item.inspected === 'boolean' && <small>{item.inspected ? 'Posting inspected · judgment pending' : 'Posting not inspected'}</small>}<p>{item.reason}</p>{item.url && <a href={item.url} target="_blank" rel="noreferrer">Inspect source</a>}</div>)}</details>}</section>}
    <div className="ops-metrics">{[
      ['Model / source requests', `${starts.filter(e => e.kind === 'request_started').length} / ${starts.filter(e => e.kind === 'search_request_started').length + calls.filter(e => e.kind === 'usage').reduce((n, e) => n + Number(e.payload.search_requests || 0), 0)}`],
      ['Input / output tokens', `${sum('input_tokens').toLocaleString()} / ${sum('output_tokens').toLocaleString()}`],
      ['Run duration', run?.duration_ms !== undefined ? `${(run.duration_ms / 1000).toFixed(1)}s` : run ? run.status : '—'],
      ['Run cost (usage-based)', run?.cost ? usd(run.cost.estimated_usd) : '—'],
    ].map(([key, value]) => <section className="panel" key={key}><small>{key}</small><strong>{value}</strong></section>)}</div>
    {!!browserActions.length && <section className="panel"><h3>Controlled browser activity</h3><p>{browserActions.filter(e => e.payload.operation === 'search').length} searches · {browserActions.filter(e => e.payload.operation === 'posting_read').length} posting reads · {events.filter(e => e.kind === 'browser_cache_hit').length} cached reads or searches</p><p className="muted">One worker. Browser navigation has no search-provider fee; model tokens are included in the run cost. Each requested URL and outcome appears in the trace.</p></section>}
    <section className="panel call-costs"><h2>Where the spend went</h2>
      <p className="muted">Costs use reported tokens and configured rates. Tavily uses a conservative credit equivalent, including free credits. These are estimates, not provider invoices.</p>
      {!!run?.cost?.unsettled_calls && <p className="alert warning">{run.cost.unsettled_calls} request(s) still reserved. While running, these may be in flight; after a failure or interruption, billing is uncertain. Reserved amounts are separate from the known estimate.</p>}
      {starts.length ? <div className="cost-table-scroll"><table className="cost-table"><thead><tr><th>Call / stage</th><th>Tokens in / out</th><th>Time</th><th>Estimate</th><th>State</th></tr></thead><tbody>{starts.map(e => {
        const p = e.payload;
        const settled = calls.find(c => c.payload.charge_id === p.charge_id && p.charge_id);
        const cost = run?.cost?.charges.find(c => c.id === p.charge_id);
        const failure = events.find(c => c.kind.includes('error') && c.payload.call_id === p.call_id);
        return <tr key={e.id}><td><a href={`#trace-${e.id}`}>{label(p.stage || p.provider)}</a><small>{String(p.model || p.provider)} · {String(p.call_id || '').slice(0, 8)}</small></td><td>{settled?.kind === 'usage' ? `${settled.payload.input_tokens} / ${settled.payload.output_tokens}` : '—'}</td><td>{settled ? `${Number(settled.payload.latency_ms) / 1000}s` : failure?.payload.latency_ms !== undefined ? `${Number(failure.payload.latency_ms) / 1000}s` : '—'}</td><td>{cost?.actual != null ? usd(cost.actual) : settled ? usd(Number(settled.payload.estimated_usd)) : `${usd(Number(p.reserved_usd))} reserved*`}</td><td>{settled ? 'Recorded' : failure ? 'Uncertain' : run && ['queued', 'running'].includes(run.status) ? 'In flight' : 'Unsettled'}</td></tr>;
      })}</tbody></table></div> : <p className="quiet-empty">Model and search charges will appear here as the run progresses.</p>}
      <small>*A reservation is a budget estimate, not a guaranteed billing maximum. Full rates and input/output cost splits are in each usage event.</small>
    </section>
  </>;
}

export function RunTrace({ events, run, error }: { events: TraceEvent[]; run?: Run; error: string }) {
  const [filter, setFilter] = useState('All');
  const shown = events.filter(e => filter === 'All' || category(e) === filter);
  return <section className="panel trace-panel"><div className="section-heading"><h2>Trace <span className="number">{events.length}</span></h2>{run && <a className="source-link" href={`/api/runs/${run.id}/trace`} download>Export JSON</a>}</div>
    <p className="muted">Inputs → model output → tools → results. Includes the context actually used. Older assessment traces contain resume data; exports may contain personal information. Hidden model reasoning is not recorded.</p>
    {error && <p role="alert" className="alert warning">{error}</p>}
    {run ? <><p className="muted">{run.status} · {new Date(run.created_at).toLocaleString()} · {run.id.slice(0, 8)}</p>
      <div className="trace-filters" aria-label="Filter trace">{['All', 'Model', 'Tools', 'Memory', 'Errors', 'Run'].map(value => <Button key={value} label={value} variant={filter === value ? 'primary' : 'secondary'} aria-pressed={filter === value} onClick={() => setFilter(value)} />)}</div>
      <div className="timeline">{shown.map(e => <details key={e.id} id={`trace-${e.id}`} className="trace-event"><summary><div><strong>{label(e.kind)}{e.payload.tool ? ` · ${label(e.payload.tool)}` : e.payload.stage ? ` · ${label(e.payload.stage)}` : ''}</strong><small>#{e.id}{e.payload.call_id ? ` · call ${String(e.payload.call_id).slice(0, 8)}` : ''}{e.payload.tool_call_id ? ` · tool ${String(e.payload.tool_call_id).slice(0, 12)}` : ''}{e.payload.latency_ms !== undefined ? ` · ${e.payload.latency_ms} ms` : ''}</small></div><time>{new Date(e.created_at).toLocaleTimeString()}</time></summary><pre>{JSON.stringify(e.payload, null, 2)}</pre></details>)}</div>
      {!shown.length && <p className="quiet-empty">{events.length ? 'No events in this category.' : 'Waiting for the first trace event.'}</p>}
    </> : <p className="quiet-empty">Choose a run to inspect its execution.</p>}
  </section>;
}

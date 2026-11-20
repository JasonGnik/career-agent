'use client';
import { useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { RunTrace } from './ops';
import type { Run, TraceEvent } from './types';

export function OperationsOverview({events,run,error,evals}:{events:TraceEvent[];run?:Run;error:string;evals:string[]}) {
  const [view,setView]=useState('Turns');
  const turns=events.filter(e=>e.kind==='request_started');
  const tools=events.filter(e=>e.kind==='tool_started');
  const memory=events.filter(e=>/memory|retrieval|context|skill_loaded/.test(e.kind));
  const usage=events.filter(e=>e.kind==='usage');
  const input=usage.reduce((n,e)=>n+Number(e.payload.input_tokens || 0),0);
  const output=usage.reduce((n,e)=>n+Number(e.payload.output_tokens || 0),0);
  const charges=run?.cost?.charges || [];
  const filtered=view==='Tools'?events.filter(e=>/tool_|browser_|search_|posting_|web_sources/.test(e.kind)):view==='Memory'?memory:events;
  return <>
    <div className="ops-metrics">{[['Turns',String(turns.length)],['Tools',String(tools.length)],['Memory',`${memory.length} events`],['Spend',run?.cost?`$${run.cost.estimated_usd.toFixed(4)}`:'—']].map(([name,value])=><section className="panel" key={name}><small>{name}</small><strong>{value}</strong></section>)}</div>
    <p className="muted">{run ? `${run.status} · ${run.duration_ms !== undefined ? (run.duration_ms/1000).toFixed(1)+' seconds' : 'duration pending'} · ${run.summary || ''}` : 'Choose an agent and run.'}</p>
    <div className="trace-filters" aria-label="Operations view">{['Turns','Tools','Memory','Spend','Evals'].map(v=><Button key={v} label={v} variant={view===v?'primary':'secondary'} aria-pressed={view===v} onClick={()=>setView(v)}/>)}</div>
    {view==='Spend'?<section className="panel"><h2>Run spend</h2><p>{input.toLocaleString()} input tokens · {output.toLocaleString()} output tokens</p><p className="muted">Reported usage × configured rates, not a provider invoice. Reserved charges are not settled spend.</p>{!!run?.cost?.unsettled_calls && <p role="status">{run.cost.unsettled_calls} unsettled request(s).</p>}<div style={{overflowX:'auto'}}><table className="cost-table"><thead><tr><th>Call</th><th>Usage-based cost</th></tr></thead><tbody>{charges.map(c=><tr key={c.id}><td>{c.id.slice(0,12)}</td><td>{c.actual == null ? 'Unsettled' : `$${c.actual.toFixed(6)}`}</td></tr>)}</tbody></table></div>{!charges.length&&<p>No recorded charges for this run.</p>}</section>:view==='Evals'?<section className="panel"><h2>Run evaluations</h2><p className="muted">Checks belong to the agent’s task and harness. A successful tool call alone does not establish a good result.</p>{run?.evaluation?Object.entries(run.evaluation).map(([k,v])=><div className="eval-row" key={k}><span>{k.replaceAll('_',' ')}</span><strong>{String(v).replaceAll('_',' ')}</strong></div>):<p>No recorded evaluation for this run.</p>}<details><summary>Evaluation criteria</summary><ul>{evals.map(e=><li key={e}>{e}</li>)}</ul></details><p className="muted">Runtime checks are automatic. Model-judge evaluation and automatic skill promotion are not implemented.</p></section>:<RunTrace key={`${run?.id}:${view}`} events={filtered} run={run} error={error}/>}
  </>;
}

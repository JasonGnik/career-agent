'use client';
import { useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { Badge } from '@astryxdesign/core/Badge';
import type { Job, Run, ResearchCitation, ExperimentBudget } from './types';

export function ExperimentAllowance({ budget }: { budget?: ExperimentBudget | null }) {
  if (!budget) return null;
  const milestone = budget.current_milestone;
  return <div className="experiment-allowance" role="status"><div><strong>{milestone ? 'Current testing milestone' : 'Shared live-testing allowance'}</strong><span>All agents and retries · ${(milestone?.authorized_usd ?? budget.cap_usd).toFixed(2)} {milestone ? 'allowance' : 'total'}</span></div><div><strong>${(milestone?.remaining_usd ?? budget.remaining_usd).toFixed(3)} remaining</strong><span>${(milestone?.actual_usd ?? budget.actual_usd).toFixed(3)} {milestone ? 'recorded this milestone' : 'recorded'} · ${budget.reserved_usd.toFixed(3)} reserved</span></div>{budget.status !== 'active' && <p>{budget.paused_reason || 'Live testing is paused.'}</p>}</div>;
}

function Citations({ items }: { items: ResearchCitation[] }) {
  return <div className="research-citations">{items.map((c, i) => <details key={`${c.source_id}-${i}`}><summary>Source {i + 1} · {c.title || new URL(c.url).hostname}</summary><blockquote>{c.quote}</blockquote><a className="source-link" href={c.url} target="_blank" rel="noreferrer">Read source ↗</a>{c.fetched_at && <small>Read {new Date(c.fetched_at).toLocaleString()}</small>}</details>)}</div>;
}

export function ResearchResult({ run, inspect }: { run: Run; inspect: (id: string, agent: string) => void }) {
  const report = run.report;
  return <section className="panel research-result"><div className="section-heading"><h3>{run.agent === 'company' ? 'Company research' : 'Recruiter research'}</h3><Badge label={run.review_status === 'blocked' ? 'Blocked · quality review' : run.status} /></div>{run.review_status === 'blocked' && <div className="alert warning" role="alert"><strong>Research blocked for quality review.</strong><p>{run.review_reason || 'The source evidence needs review. Do not rely on these findings until it has been corrected.'}</p></div>}<p>{run.summary}</p>
    {report && <><p className="muted">{report.company} · Checked {new Date(report.checked_at).toLocaleString()}</p>{report.identity && <div className="research-unknowns"><strong>{report.identity.status === 'observed_employer_source_read' ? 'Observed employer source inspected' : 'Employer attribution needs review'}</strong><p>{report.identity.note}</p>{report.identity.observed_company_url && <a href={report.identity.observed_company_url} target="_blank" rel="noreferrer">Employer link from the job posting ↗</a>}</div>}
      {report.findings.map((f, i) => <article className="research-finding" key={i}><small>{f.category.replaceAll('_', ' ')}</small><p>{f.claim}</p><Citations items={f.citations} /></article>)}
      {report.contacts.map((c, i) => <article className="research-finding" key={i}><h4>{c.name}</h4><p>{c.role} · {c.company}</p><Badge label={c.relationship.replaceAll('_', ' ')} /><p className="muted">Public affiliation evidence; current status is not independently confirmed.</p><a className="source-link" href={c.profile_url} target="_blank" rel="noreferrer">View professional source ↗</a><Citations items={c.citations} /></article>)}
      {run.agent === 'recruiter' && report.status === 'no_supported_contacts' && !report.contacts.length && <p className="quiet-empty">No sufficiently supported recruiting contact found. No contact details were guessed.</p>}
      {!!report.unknowns.length && <div className="research-unknowns"><h4>Still unknown</h4><ul>{report.unknowns.map((u, i) => <li key={i}>{u}</li>)}</ul></div>}
    </>}
    <button className="text-button" onClick={() => inspect(run.id, run.agent)}>Inspect trace and cost →</button>
  </section>;
}

export function ResearchWorkspace({ agent, jobs, runs, busy, ready, queue, inspect }: { agent: string; jobs: Job[]; runs: Run[]; busy: boolean; ready: boolean; queue: (jobId: string, agents: string[], refresh: boolean) => void; inspect: (id: string, agent: string) => void }) {
  const [selected, setSelected] = useState('');
  const job = jobs.find(j => j.id === selected) || jobs[0];
  const reports = runs.filter(r => r.result_type === 'research' && r.agent === agent && r.job?.id === job?.id);
  const current = reports[0];
  const [showReport, setShowReport] = useState(true);
  const active = reports.some(r => ['queued', 'running'].includes(r.status));
  return <section className="research-workspace"><div className="panel"><h2>Research an opportunity</h2><p className="muted">Choose a discovered job. Research runs through one shared worker, with a separate trace and memory for each specialist.</p>
    {jobs.length ? <><label>Opportunity<select value={job?.id || ''} onChange={e => { setSelected(e.target.value); setShowReport(true); }}>{jobs.map(j => <option key={j.id} value={j.id}>{j.title} · {j.company}</option>)}</select></label><div className="button-row">{current ? <Button label={showReport ? 'Hide saved report' : 'View saved report'} variant="secondary" onClick={() => setShowReport(!showReport)} /> : <Button label={active ? 'Research queued or running' : 'Run research'} variant="primary" isDisabled={busy || !ready || active || !job || job.review_status === 'blocked' || ['unreadable', 'closed'].includes(job.availability)} onClick={() => job && queue(job.id, [agent], false)} />}</div>{current && <><p className="muted">Viewing this saved report makes no model or search calls.</p><details className="source-settings"><summary>Developer · run research again</summary><p className="muted">A new run uses API credit and may reuse cached sources. It does not guarantee newer evidence. The existing report remains in run history.</p><Button label={active ? 'Research queued or running' : 'Run again · uses API credit'} variant="secondary" isDisabled={busy || !ready || active || !job || job.review_status === 'blocked' || ['unreadable', 'closed'].includes(job.availability)} onClick={() => job && queue(job.id, [agent], true)} /></details></>}</> : <p className="quiet-empty">Run discovery first. Your jobs will be available here.</p>}
  </div>{current && showReport && <ResearchResult run={current} inspect={inspect} />}</section>;
}

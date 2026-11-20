'use client';
import { useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { Badge } from '@astryxdesign/core/Badge';
import { ArrowRight, FileText, Layers3 } from 'lucide-react';
import type { AppState, Material, MaterialInput, Campaign, CampaignInput, Run, WritingCitation } from './types';

const isResume = (m: Material) => ['resume', 'resume_variant'].includes(m.kind);
const stamp = (value?: string) => value ? new Date(value).toLocaleString() : 'Saved version';
const readable = (value: string) => value.replaceAll('_', ' ');
const activeCampaign = (status: string) => ['queued', 'running', 'discovering', 'preparing'].includes(status);
const campaignLabel = (status: string, paused: boolean) => paused && activeCampaign(status) ? 'Waiting for budget review' : readable(status);

export function MaterialWorkspace({ materials, documents, busy, save, loadDocument }: {
  materials: Material[]; documents: AppState['documents']; busy: boolean;
  save: (input: MaterialInput) => Promise<boolean>; loadDocument: (id: string) => Promise<{ name: string; text: string }>;
}) {
  const [selected, setSelected] = useState('');
  const [kind, setKind] = useState<'resume' | 'cover_letter'>('resume');
  const [name, setName] = useState('');
  const [family, setFamily] = useState('');
  const [text, setText] = useState('');
  const [version, setVersion] = useState<number>();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [dirty, setDirty] = useState(false);
  function choose(m?: Material) {
    setSelected(m?.id || ''); setKind(m ? isResume(m) ? 'resume' : 'cover_letter' : 'resume');
    setName(m?.name || ''); setFamily(m?.role_family || ''); setText(m?.text || '');
    setVersion(m?.version); setDirty(false); setError('');
  }
  async function seed(id: string) {
    setLoading(true); setError('');
    try { const doc = await loadDocument(id); choose(); setName(doc.name.replace(/\.[^.]+$/, '') + ' · base'); setText(doc.text); setDirty(true); }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not load the resume.'); }
    finally { setLoading(false); }
  }
  return <section className="materials-workspace" aria-label="Reusable application materials">
    <div className="section-heading"><div><h2>Edit your materials</h2><p className="muted">Keep a strong starting point. Each save preserves a version; the writer works from a snapshot.</p></div><Button label="New text version" variant="secondary" isDisabled={dirty || busy || loading} onClick={() => choose()} /></div>
    <div className="materials-grid"><aside className="panel material-library"><h3>Saved text versions</h3>
      {materials.length ? materials.map(m => <button key={m.id} className={`material-choice ${selected === m.id ? 'selected' : ''}`} disabled={dirty || busy || loading} onClick={() => choose(m)}><FileText size={17} /><span><strong>{m.name}</strong><small>{isResume(m) ? 'Resume' : 'Cover letter'} · v{m.version}{m.role_family ? ` · ${m.role_family}` : ''}</small></span></button>) : <p className="quiet-empty">Start from your uploaded resume, or write a cover-letter base in the editor.</p>}
      {documents.length > 0 && <div className="material-seed"><h4>Start from an upload</h4>{documents.map(d => <Button key={d.id} label={`Use ${d.name}`} variant="secondary" isDisabled={dirty || busy || loading} onClick={() => seed(d.id)} />)}</div>}
      {dirty && <p className="muted">Save or discard your edits before switching materials.</p>}
    </aside><form className="panel material-editor" onSubmit={async e => { e.preventDefault(); const ok = await save({ name: name.trim(), kind, text, role_family: family.trim(), ...(selected ? { base_id: selected, expected_version: version } : {}) }); if (ok) choose(); }}>
      <h3>{selected ? 'Edit a saved version' : 'Edit a resume or letter'}</h3>
      {error && <p role="alert" className="alert error">{error}</p>}
      <div className="form-grid"><label>Material type<select value={kind} disabled={!!selected || busy || loading} onChange={e => { setKind(e.target.value as typeof kind); setDirty(true); }}><option value="resume">Resume variant</option><option value="cover_letter">Cover-letter base</option></select></label><label>Name<input disabled={busy || loading} required maxLength={120} value={name} onChange={e => { setName(e.target.value); setDirty(true); }} placeholder={kind === 'resume' ? 'AI implementation · base resume' : 'My cover-letter base'} /></label></div>
      <label>Role family <span className="optional-label">Optional</span><input disabled={busy || loading} maxLength={200} value={family} onChange={e => { setFamily(e.target.value); setDirty(true); }} placeholder="AI implementation, project operations…" /></label>
      <label>{kind === 'resume' ? 'Resume text' : 'Cover-letter text'}<textarea disabled={busy || loading} className="material-text" required minLength={20} maxLength={40000} value={text} onChange={e => { setText(e.target.value); setDirty(true); }} placeholder={kind === 'resume' ? 'Your real experience and accomplishments…' : 'Your preferred opening, voice and strongest examples. Job and company details can be adapted for each draft.'} /></label>
      <p className="muted">Save to keep a local material version. Source facts stay separate from company research. Saving does not call a model.</p>{dirty && <p className="alert warning" role="status">Unsaved editor changes. Save before leaving Materials or reloading the page; unsaved text will be lost.</p>}
      <div className="button-row"><Button type="submit" label={selected ? 'Save new version' : 'Save text version'} variant="primary" isDisabled={busy || loading || !dirty || !name.trim() || text.trim().length < 20} />{dirty && <Button label="Discard editor changes" variant="secondary" isDisabled={busy || loading} onClick={() => choose(materials.find(m => m.id === selected))} />}</div>
    </form></div>
  </section>;
}

export function CampaignWorkspace({ data, busy, create, resume, inspect, review }: {
  data: AppState; busy: boolean; create: (body: CampaignInput) => void;
  resume: (id: string) => void; inspect: (id: string, agent: string) => void; review: (id: string) => void;
}) {
  const [source, setSource] = useState('linkedin_browser');
  const [target, setTarget] = useState(5);
  const [cover, setCover] = useState(true);
  const [company, setCompany] = useState(false);
  const [recruiter, setRecruiter] = useState(false);
  const [selected, setSelected] = useState('');
  const campaigns = data.campaigns || [];
  const campaign = campaigns.find(c => c.id === selected) || campaigns[0];
  const ready = source === 'linkedin_browser' ? data.browser?.ready : source === 'web' ? data.provider.ready : (data.provider.model_ready ?? data.provider.ready);
  const hasResume = !!data.documents.length || !!data.materials?.some(isResume);
  const funded = !data.experiment_budget || (data.experiment_budget.status === 'active' && data.experiment_budget.remaining_usd > 0);
  const active = campaigns.some(c => activeCampaign(c.status));
  const budgetPaused = data.experiment_budget?.status === 'paused';
  return <section className="campaign-workspace" aria-label="Discovery to drafts">
    <div className="panel campaign-create"><div className="section-heading"><div><span className="eyebrow">DISCOVERY → DRAFTS</span><h2>Prepare your next applications.</h2><p className="muted">Find a batch of jobs and prepare materials you can review. Research is optional.</p></div><Layers3 size={27} /></div>
      <div className="form-grid"><label>Job source<select value={source} onChange={e => setSource(e.target.value)}><option value="linkedin_browser">LinkedIn · dedicated browser</option><option value="web">Public web · Tavily</option><option value="greenhouse">Configured employer boards</option></select></label><label>Target jobs<select value={target} onChange={e => setTarget(Number(e.target.value))}>{[5, 10, 20].map(n => <option key={n} value={n}>{n} jobs</option>)}</select></label></div>
      <div className="campaign-options"><label><input type="checkbox" checked={cover} onChange={e => setCover(e.target.checked)} /><span>Prepare cover letters<small>Use your base when available; tailor with resume facts.</small></span></label><label><input type="checkbox" checked={company} onChange={e => setCompany(e.target.checked)} /><span>Company research<small>Add public company context before writing.</small></span></label><label><input type="checkbox" checked={recruiter} onChange={e => setRecruiter(e.target.checked)} /><span>Recruiter research<small>Find supported contacts; no messages are sent.</small></span></label></div>
      {!hasResume && <p className="alert warning">Add a resume in Materials before preparing drafts.</p>}
      {source === 'linkedin_browser' && <BrowserReadiness data={data} />}{!ready && source !== 'linkedin_browser' && <p className="muted">{source === 'linkedin_browser' ? data.browser?.blocked || data.browser?.note || 'The dedicated browser or model needs setup.' : data.provider.missing.join(' · ')}</p>}
      <div className="button-row"><Button label={budgetPaused ? 'Waiting for budget review' : active ? 'Batch in progress' : `Find and prepare ${target} jobs`} variant="primary" isDisabled={busy || active || !hasResume || !ready || !funded || ((company || recruiter) && !data.provider.ready) || (source === 'greenhouse' && !data.preferences.boards.length)} onClick={() => create({ source, max_results: target, cover_letter: cover, company_research: company, recruiter_research: recruiter })} /><span className="muted">Drafts only · shared testing budget</span></div>
    </div>
    {campaigns.length > 0 && <><div className="section-heading"><h2>Batch progress</h2><label>Batch<select value={campaign?.id || ''} onChange={e => setSelected(e.target.value)}>{campaigns.map(c => <option key={c.id} value={c.id}>{stamp(c.created_at)} · {c.max_results} jobs · {campaignLabel(c.status, budgetPaused)}</option>)}</select></label></div>{campaign && <CampaignProgress campaign={campaign} data={data} busy={busy} resume={resume} inspect={inspect} review={review} />}</>}
  </section>;
}

function CampaignProgress({ campaign, data, busy, resume, inspect, review }: { campaign: Campaign; data: AppState; busy: boolean; resume: (id: string) => void; inspect: (id: string, agent: string) => void; review: (id: string) => void }) {
  const rows = campaign.jobs || [];
  const discovery = data.runs.find(r => r.id === campaign.discovery_run_id);
  const prepared = rows.filter(j => j.status === 'draft_ready').length;
  const budgetPaused = data.experiment_budget?.status === 'paused';

  return <div className="panel campaign-progress"><div className="section-heading"><div><Badge label={campaignLabel(campaign.status, budgetPaused)} /><p>{campaign.summary || 'Progress is saved after each stage.'}</p></div>{campaign.cost && <div className="campaign-cost"><strong>${campaign.cost.estimated_usd.toFixed(4)}</strong><small>Recorded usage cost</small>{!!campaign.cost.reserved_usd && <small>${campaign.cost.reserved_usd.toFixed(4)} pending</small>}</div>}</div>
    <div className="batch-flow" aria-label="Campaign stages"><div className={!budgetPaused && discovery?.status === 'running' ? 'current' : ''}><strong>Discover</strong><span>{discovery?.goal?.accepted_count ?? rows.length} / {campaign.max_results} jobs</span></div><ArrowRight size={16} /><div className={!budgetPaused && rows.some(j => /research/.test(j.status)) ? 'current' : ''}><strong>Research</strong><span>{campaign.company_research || campaign.recruiter_research ? 'Selected specialists' : 'Skipped by choice'}</span></div><ArrowRight size={16} /><div className={!budgetPaused && rows.some(j => j.status === 'drafting') ? 'current' : ''}><strong>Prepare drafts</strong><span>{prepared} ready to review</span></div></div>
    {budgetPaused && activeCampaign(campaign.status) && <p className="alert warning">Queued stages are waiting for budget review. {data.experiment_budget?.paused_reason || 'No new paid requests will start while accounting is paused.'}</p>}
    {!!campaign.reused_runs && <p className="muted">{campaign.reused_runs} existing run(s) reused. Their original costs are not charged again to this batch.</p>}{campaign.stop_reason && <p className="alert warning">Stopped: {readable(campaign.stop_reason)}. Completed work is preserved.</p>}
    <div className="button-row">{campaign.discovery_run_id && <Button label="Discovery trace" variant="secondary" onClick={() => inspect(campaign.discovery_run_id!, 'opportunity')} />}{['partial', 'interrupted', 'failed', 'paused'].includes(campaign.status) && <Button label="Resume unfinished work" variant="secondary" isDisabled={busy || budgetPaused} onClick={() => resume(campaign.id)} />}</div>
    {rows.length > 0 ? <div className="campaign-job-list">{rows.map(row => { const job = data.jobs.find(j => j.id === row.job_id); const sourceHeld = row.job_snapshot?.review_status === 'blocked' || job?.review_status === 'blocked'; const reason = sourceHeld ? row.job_snapshot?.review_reason || job?.review_reason || row.reason : row.reason; return <article key={row.job_id} className="campaign-job"><div><h3>{row.title || job?.title || 'Discovered job'}</h3><p className="muted">{row.company || job?.company}</p><Badge label={sourceHeld ? 'Source held · needs review' : row.status === 'queued' && budgetPaused ? 'Queued · waiting for budget review' : readable(row.status)} />{reason && <p>{reason}</p>}{row.research_warnings?.map((w, i) => <p className="muted" key={i}>{w}</p>)}</div><div className="button-row">{row.writing_run_id && <Button label="Review draft" variant="primary" onClick={() => review(row.writing_run_id!)} />}{row.company_run_id && <Button label="Company evidence" variant="secondary" onClick={() => inspect(row.company_run_id!, 'company')} />}{row.recruiter_run_id && <Button label="Recruiter evidence" variant="secondary" onClick={() => inspect(row.recruiter_run_id!, 'recruiter')} />}</div></article>; })}</div> : <p className="quiet-empty">Jobs appear here after discovery. You can follow each tool call in its trace.</p>}
  </div>;
}

function Evidence({ citations = [] }: { citations?: WritingCitation[] }) { return <div className="writing-evidence">{citations.map((c, i) => <details key={`${c.source_id}-${i}`}><summary>{readable(c.source_kind || 'source')} · source {i + 1}</summary><blockquote>{c.quote}</blockquote><small>{c.source_id}</small></details>)}</div>; }

export function WritingReview({ run, inspect, saveBase, busy, budgetPaused = false }: { run: Run; inspect: (id: string, agent: string) => void; saveBase: (input: MaterialInput) => Promise<boolean>; busy: boolean; budgetPaused?: boolean }) {
  const report = run.writing_report;
  const [document, setDocument] = useState<'resume' | 'cover_letter'>('resume');
  const [editing, setEditing] = useState(false);
  const [edited, setEdited] = useState('');
  const [saved, setSaved] = useState(false);
  const text = report ? document === 'resume' ? report.resume_text : report.cover_letter_text || '' : '';
  const base = report ? document === 'resume' ? report.base_resume_text : report.base_cover_letter_text || '' : '';
  const changes = report?.changes.filter(c => c.document === document) || [];
  const unsavedDraft = editing && !saved && edited !== text;
  function switchDocument(next: typeof document) { setDocument(next); setEditing(false); setEdited(''); setSaved(false); }
  function download() { const blob = new Blob([editing ? edited : text], { type: 'text/plain;charset=utf-8' }); const url = URL.createObjectURL(blob); const a = window.document.createElement('a'); a.href = url; a.download = `${document}-${run.job?.company || 'draft'}.txt`; a.click(); URL.revokeObjectURL(url); }
  return <section className="panel writing-review"><div className="section-heading"><div><span className="eyebrow">APPLICATION WRITING</span><h2>{run.job?.title || 'Application draft'}</h2><p className="muted">{run.job?.company} · {stamp(run.created_at)}</p></div><Badge label={run.review_status === 'blocked' ? 'Blocked · quality review' : run.status === 'queued' && budgetPaused ? 'Queued · budget review' : readable(report?.status || run.status)} /></div>
    {run.review_status === 'blocked' && <div className="alert warning" role="alert"><strong>Draft blocked for quality review.</strong><p>{run.review_reason || 'The source evidence needs review. Do not use these materials until it has been corrected.'}</p></div>}
    {run.review_status === 'needs_revision' && <div className="alert warning"><strong>Writing review found a correction.</strong><p>{run.review_reason}</p></div>}
    {run.stale && run.review_status !== 'blocked' && <p className="alert warning">A source document, saved base, or job posting has changed since this draft. The original draft is preserved; prepare a new version when you want to use the updated inputs.</p>}
    {!!run.job?.review_notes?.length && <div className="research-unknowns"><h3>Source review notes</h3><ul>{run.job.review_notes.map((note, i) => <li key={i}>{note}</li>)}</ul></div>}
    <p>{run.summary}</p><p className="muted">Review the facts, wording and formatting before using these materials. Nothing has been submitted.</p>
    {!report ? <p className="quiet-empty">{run.status === 'queued' ? budgetPaused ? 'Queued; waiting for budget review. The writer has not started.' : 'Queued; waiting for the shared worker. The writer has not started.' : run.status === 'running' ? 'The writer is preparing a reviewable draft.' : 'No draft report was saved. Inspect the trace for the outcome.'}</p> : <>
      <div className="draft-tabs"><button disabled={unsavedDraft || busy} aria-pressed={document === 'resume'} onClick={() => switchDocument('resume')}>Resume</button>{report.cover_letter_text !== null && <button disabled={unsavedDraft || busy} aria-pressed={document === 'cover_letter'} onClick={() => switchDocument('cover_letter')}>Cover letter</button>}</div>
      <div className="draft-columns"><div><h3>Starting version</h3><p className="muted">{(document === 'resume' ? report.resume_base : report.cover_letter_base)?.name || 'From source facts'}{(document === 'resume' ? report.resume_base : report.cover_letter_base)?.version ? ` · v${(document === 'resume' ? report.resume_base : report.cover_letter_base)!.version}` : ''}</p><pre className="document-preview">{base || 'No existing base; prepared from source facts.'}</pre></div><div><h3>Prepared draft</h3>{editing ? <label className="sr-only-label">Edit prepared draft<textarea disabled={busy} className="material-text" aria-label="Edit prepared draft" value={edited} onChange={e => { setEdited(e.target.value); setSaved(false); }} maxLength={40000} /></label> : <pre className="document-preview">{text || 'No draft content.'}</pre>}</div></div>
      {unsavedDraft && <p className="alert warning" role="status">Unsaved draft edits. Save as a reusable material or download your text before leaving this draft or reloading. Save or discard edits to switch documents.</p>}
      <div className="button-row"><Button label={editing ? 'Discard local edits' : 'Edit draft'} variant="secondary" isDisabled={busy} onClick={() => { setEditing(!editing); setEdited(text); setSaved(false); }} />{editing && <Button label="Save as reusable material" variant="primary" isDisabled={busy || saved || edited.trim().length < 20} onClick={async () => { const ok = await saveBase({ kind: document, name: `${run.job?.company || 'Reviewed'} · ${document === 'resume' ? 'resume' : 'cover letter'}`, text: edited, role_family: run.job?.title || '' }); if (ok) setSaved(true); }} />}<Button label="Download text" variant="secondary" onClick={download} /></div>{saved && <p role="status">Your edited text is saved in Materials as a reusable version. The original run remains unchanged.</p>}
      {report.diffs && <details className="source-evidence"><summary>Complete text diff</summary><pre>{report.diffs[document] || 'No text changes.'}</pre></details>}<h3>What changed</h3>{changes.length ? changes.map((c, i) => <article className="writing-change" key={i}><p>{c.reason}</p>{c.before && <div><small>Before</small><blockquote>{c.before}</blockquote></div>}<div><small>After</small><blockquote>{c.after || 'Removed from this version.'}</blockquote></div><Evidence citations={c.citations} /></article>) : <p className="quiet-empty">No changes recorded for this document.</p>}
      {!!report.unknowns?.length && <div className="research-unknowns"><h3>Needs your attention</h3><ul>{report.unknowns.map((u, i) => <li key={i}>{u}</li>)}</ul></div>}
      <details className="source-evidence"><summary>Source evidence used by the writer</summary><Evidence citations={report.citations} /></details>
    </>}
    <Button label="Inspect writer trace and cost" variant="secondary" onClick={() => inspect(run.id, 'writing')} />
  </section>;
}

export function browserReadinessLabel(data: AppState): string {
  const b = data.browser;
  if (!(data.provider.model_ready ?? data.provider.ready)) return 'Model setup needed';
  if (b?.blocked) return 'Browser access paused';
  if (!b?.configured) return 'Dedicated browser not open';
  const searches = (b.search_limit ?? 0) - (b.searches_used ?? 0);
  const reads = (b.posting_read_limit ?? 0) - (b.posting_reads_used ?? 0);
  if (b.cached_only || (reads <= 0 && (b.cached_readable_count ?? 0) > 0)) return 'Cached evidence only';
  if (reads <= 0 || (searches <= 0 && !(b.cached_leads_count ?? 0))) return 'Browser allowance reached';
  if (searches <= 0) return 'Known leads available';
  return b.ready ? 'Ready for controlled discovery' : 'Browser needs attention';
}

export function BrowserReadiness({ data }: { data: AppState }) {
  const b = data.browser;
  return <div className="browser-readiness" role="status"><strong>{browserReadinessLabel(data)}</strong><p>{b?.blocked || (!(data.provider.model_ready ?? data.provider.ready) ? data.provider.model_missing?.join(' · ') : !b?.configured ? 'Open the dedicated Google Chrome for Testing window and sign into LinkedIn there.' : (b?.posting_reads_used ?? 0) >= (b?.posting_read_limit ?? 0) ? 'New browser actions need an updated testing allowance. Saved evidence retains its original observation date.' : 'One worker searches and selects job details. Sign-in is checked during a controlled action; a connection alone does not verify it.')}</p><small>{b?.searches_used ?? 0} / {b?.search_limit ?? 0} results pages · {b?.posting_reads_used ?? 0} / {b?.posting_read_limit ?? 0} detail selections or posting visits</small></div>;
}

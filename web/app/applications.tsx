'use client';
import { useEffect, useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { ArrowUpRight, CheckCircle2, ClipboardList, FileText, TrendingUp } from 'lucide-react';
import type { ApplicationReview, Job } from './types';

type Profile = { first_name: string; last_name: string; email: string; phone?: string; location?: string; answers?: Record<string, string> };
type ApplicationEvent = { id: string; status: string; occurred_at: string; note?: string; origin?: string };
type FormPreview = { status: string; url: string; title: string; fingerprint: string; preparation_version: number; fill_plan: { field: string; label: string }[]; missing_fields: { label: string; reason: string }[]; filled_fields?: string[]; submitted: false };
type Application = { id: string; job_id: string; job: { title: string; company: string; url?: string }; url?: string; status: string; version: number; missing_fields: string[]; base_resume: { source_id: string; name: string; text_sha256: string; original_available: boolean } | null; profile?: Profile; events: ApplicationEvent[]; capability?: string; form_preview?: FormPreview | null };
type Milestone = 'submitted' | 'interview' | 'offer' | 'accepted' | 'rejected';
type SeriesPoint = { date: string } & Record<Milestone, number>;
type Tracker = { totals: Record<Milestone, number>; current: Record<string, number>; no_response: number; no_response_days: number; series: SeriesPoint[] };
export type ApplicationsData = { jobs: Job[]; documents: { id: string; name: string; characters?: number }[]; applications?: Application[]; application_profile?: Partial<Profile>; application_tracker?: Tracker; application_reviews?: ApplicationReview[] };
const labels: Record<string, string> = { needs_input: 'Needs your input', prepared: 'Prepared · not submitted', submitted: 'Applied', interview: 'Interview', offer: 'Offer', accepted: 'Offer accepted', rejected: 'Rejected', withdrawn: 'Withdrawn' };
const lines: { key: Milestone; label: string; color: string; dash?: string }[] = [
  { key: 'submitted', label: 'Applied', color: '#2455ca' }, { key: 'interview', label: 'Interviews', color: '#17745c', dash: '8 4' },
  { key: 'offer', label: 'Offers', color: '#8a5a00', dash: '3 3' }, { key: 'accepted', label: 'Accepted', color: '#8c3b92', dash: '10 3 2 3' },
  { key: 'rejected', label: 'Rejected', color: '#ae4942', dash: '12 5' },
];
const stamp = (value: string) => new Date(value.length === 10 ? `${value}T12:00:00` : value).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
const missingLabels: Record<string, string> = { first_name: 'Add your first name', last_name: 'Add your last name', email: 'Add your email address', resume: 'Choose a base resume', original_resume_file: 'Upload the original resume file in Materials' };
const blankProfile: Profile = { first_name: '', last_name: '', email: '', phone: '', location: '', answers: {} };

function TrackerChart({ tracker }: { tracker?: Tracker }) {
  const points = tracker?.series || [];
  const max = Math.max(1, ...points.flatMap(p => lines.map(l => p[l.key] || 0)));
  const left = 46, top = 18, width = 680, height = 184;
  const dates = points.map(p => Date.parse(`${p.date}T12:00:00Z`));
  const duration = dates.length > 1 ? dates[dates.length - 1] - dates[0] : 0;
  const x = (i: number) => left + (duration > 0 ? (dates[i] - dates[0]) / duration * width : width / 2);
  const y = (value: number) => top + height - value / max * height;
  return <section className="panel application-chart"><div className="feedback-heading"><TrendingUp size={19} /><h2>Your progress over time</h2></div><p className="muted">Cumulative applications and outcomes. Each application counts once per milestone.</p>
    <div className="tracker-legend">{lines.map(line => <span key={line.key}><i style={{ background: line.color }} />{line.label}</span>)}</div>
    {points.length ? <><svg viewBox="0 0 750 240" role="img" aria-label={`Application history: ${lines.map(l => `${tracker?.totals[l.key] || 0} ${l.label.toLowerCase()}`).join(', ')}. Data table follows.`}>
      {[0, .5, 1].map(f => <g key={f}><line x1={left} x2={left + width} y1={y(max * f)} y2={y(max * f)} stroke="var(--line)" /><text x={left - 10} y={y(max * f) + 4} textAnchor="end" fontSize={11} fill="var(--muted)">{Number((max * f).toFixed(1))}</text></g>)}
      {lines.map(line => <g key={line.key}><polyline fill="none" stroke={line.color} strokeWidth={2.5} strokeDasharray={line.dash} points={points.map((p, i) => `${x(i)},${y(p[line.key] || 0)}`).join(' ')} />{points.map((p, i) => <circle key={p.date} cx={x(i)} cy={y(p[line.key] || 0)} r={3} fill={line.color}><title>{p.date}: {p[line.key] || 0} {line.label.toLowerCase()}</title></circle>)}</g>)}
      <text x={left} y={230} fontSize={11} fill="var(--muted)">{stamp(points[0].date)}</text>{points.length > 1 && <text x={left + width} y={230} textAnchor="end" fontSize={11} fill="var(--muted)">{stamp(points[points.length - 1].date)}</text>}
    </svg><details className="tracker-table"><summary>View chart data</summary><div><table><thead><tr><th>Date</th>{lines.map(l => <th key={l.key}>{l.label}</th>)}</tr></thead><tbody>{points.map(p => <tr key={p.date}><th>{p.date}</th>{lines.map(l => <td key={l.key}>{p[l.key] || 0}</td>)}</tr>)}</tbody></table></div></details></> : <div className="tracker-empty"><TrendingUp size={27} /><strong>Your story starts with the first application.</strong><p>Your first confirmed submission starts this chart. Jobs found during discovery are not counted as applications.</p></div>}
  </section>;
}

function ApplicationProfile({ profile, busy, onSave }: { profile?: Partial<Profile>; busy: boolean; onSave: (profile: Profile) => Promise<boolean> }) {
  const [form, setForm] = useState<Profile>({ ...blankProfile, ...profile });
  const [dirty, setDirty] = useState(false);
  useEffect(() => { if (!dirty) setForm({ ...blankProfile, ...profile }); }, [profile, dirty]);
  const update = (key: keyof Profile, value: string) => { setForm({ ...form, [key]: value }); setDirty(true); };
  return <section className="panel application-profile"><div className="feedback-heading"><ClipboardList size={19} /><h2>Your application details</h2></div><p className="muted">Filled from your resume when recognizable. Check these once; we reuse them for every application. Your edits are preserved.</p>
    <form onSubmit={async e => { e.preventDefault(); if (await onSave(form)) setDirty(false); }}><div className="application-form-grid">
      <label>First name<input required autoComplete="given-name" maxLength={100} value={form.first_name} disabled={busy} onChange={e => update('first_name', e.target.value)} /></label>
      <label>Last name<input required autoComplete="family-name" maxLength={100} value={form.last_name} disabled={busy} onChange={e => update('last_name', e.target.value)} /></label>
      <label>Email<input required type="email" autoComplete="email" maxLength={254} value={form.email} disabled={busy} onChange={e => update('email', e.target.value)} /></label>
      <label>Phone <span className="optional-label">Optional</span><input autoComplete="tel" maxLength={50} value={form.phone || ''} disabled={busy} onChange={e => update('phone', e.target.value)} /></label>
      <label>Address or location <span className="optional-label">Optional</span><input autoComplete="address-level2" maxLength={200} value={form.location || ''} disabled={busy} onChange={e => update('location', e.target.value)} /></label>
    </div><Button className="button" label="Save application details" type="submit" variant="secondary" isDisabled={busy || !dirty} />{dirty && <p className="muted">You have unsaved application details.</p>}</form>
  </section>;
}

function ApplicationDetail({ application, documents, busy, onEvent, onRefresh, onInspect, onFill }: { application: Application; documents: ApplicationsData['documents']; busy: boolean; onEvent: (id: string, body: unknown) => Promise<boolean>; onRefresh: (id: string, expectedVersion: number, documentId?: string) => Promise<boolean>; onInspect?: (id: string, url: string) => Promise<boolean>; onFill?: (id: string, fingerprint: string, employerConfirmed: boolean) => Promise<boolean> }) {
  const [status, setStatus] = useState(application.status === 'prepared' || application.status === 'needs_input' ? 'submitted' : application.status === 'submitted' ? 'interview' : application.status === 'interview' ? 'offer' : application.status === 'offer' ? 'accepted' : '');
  const [note, setNote] = useState('');
  const [replacement, setReplacement] = useState('');
  const choices: Record<string, string[]> = { needs_input: ['submitted', 'withdrawn'], prepared: ['submitted', 'withdrawn'], submitted: ['interview', 'offer', 'rejected', 'withdrawn'], interview: ['interview', 'offer', 'rejected', 'withdrawn'], offer: ['accepted', 'rejected', 'withdrawn'] };
  const available = choices[application.status] || [];
  const value = available.includes(status) ? status : available[0] || '';
  const url = application.url || application.job.url;
  const safeUrl = url && /^https?:\/\//i.test(url) ? url : undefined;
  return <section className="panel application-detail"><div className="application-detail-head"><div><span className="eyebrow">APPLICATION REVIEW</span><h2>{application.job.title}</h2><p className="muted">{application.job.company}</p></div><span className="fit-pill">{labels[application.status] || application.status}</span></div>
    <div className="application-resume"><FileText size={20} /><div><strong>{application.base_resume?.name || 'No resume selected'}</strong><small>Base resume · packet version {application.version} · {application.base_resume?.original_available ? 'Original file preserved' : 'Original file needed'}</small></div></div>
    {!!application.missing_fields?.length && <div className="application-missing"><strong>Details needed</strong><ul>{application.missing_fields.map(field => <li key={field}>{missingLabels[field] || field.replaceAll('_', ' ')}</li>)}</ul><p>Update your application details or upload your original resume in Materials, then refresh this packet.</p></div>}
    <div className="button-row">{['prepared', 'needs_input'].includes(application.status) && <><label>Resume for this packet<select value={replacement} onChange={e => setReplacement(e.target.value)} disabled={busy}><option value="">Keep current resume</option>{documents.map(doc => <option key={doc.id} value={doc.id}>{doc.name}</option>)}</select></label><Button className="button" label="Refresh packet" variant="secondary" isDisabled={busy} onClick={() => onRefresh(application.id, application.version, replacement || undefined)} /></>}{safeUrl && <a className="source-link" href={safeUrl} target="_blank" rel="noreferrer">Open job posting <ArrowUpRight size={14} /></a>}</div>
    <p className="muted application-capability">This packet is saved locally. It does not count as an application until submission is confirmed.</p>{onInspect && onFill && ['prepared', 'needs_input'].includes(application.status) && <EmployerForm key={`${application.id}:${application.version}:${application.form_preview?.fingerprint || "new"}`} application={application} busy={busy} onInspect={onInspect} onFill={onFill} />}
    {available.length > 0 && <details><summary>Manually correct a status</summary><form className="application-update" onSubmit={async e => { e.preventDefault(); const body = { status: value, note: note.trim(), idempotency_key: crypto.randomUUID(), ...(value === 'submitted' ? { evidence: { kind: 'user_report', text: note.trim() } } : {}) }; if (await onEvent(application.id, body)) setNote(''); }}><h3>Record an update</h3><p className="muted">Use this after an action happens outside the app. Recording “Applied” does not submit anything.</p><label>What happened?<select disabled={busy} value={value} onChange={e => setStatus(e.target.value)}>{available.map(s => <option key={s} value={s}>{labels[s]}</option>)}</select></label><label>{value === 'submitted' ? 'How was submission confirmed?' : 'Details'}<textarea required rows={2} maxLength={1000} disabled={busy} value={note} onChange={e => setNote(e.target.value)} placeholder={value === 'submitted' ? 'For example: I submitted on the company website and saw the confirmation page.' : 'For example: received an interview invitation by email.'} /></label><Button className="button" label="Record update" variant="secondary" type="submit" isDisabled={busy || !note.trim()} /></form></details>}
    <details className="application-history"><summary>Activity history ({application.events?.length || 0})</summary>{application.events?.map(event => <div className="application-history-event" key={event.id}><CheckCircle2 size={15} /><div><strong>{labels[event.status] || event.status}</strong><small>{stamp(event.occurred_at)} · {(event.origin || 'recorded').replaceAll('_', ' ')}</small>{event.note && <p>{event.note}</p>}</div></div>)}</details>
  </section>;
}

function EmployerForm({ application, busy, onInspect, onFill }: { application: Application; busy: boolean; onInspect: (id: string, url: string) => Promise<boolean>; onFill: (id: string, fingerprint: string, employerConfirmed: boolean) => Promise<boolean> }) {
  const preview = application.form_preview;
  const [url, setUrl] = useState(preview?.url || '');
  const [confirmed, setConfirmed] = useState(false);
  const valid = /^https:\/\/(?:(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io\/[^/?#]+\/jobs\/\d+|jobs(?:\.eu)?\.lever\.co\/[^/?#]+\/[^/?#]+\/apply|jobs\.ashbyhq\.com\/[\w-]+\/[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}(?:\/application)?)\/?(?:[?#].*)?$/.test(url.trim());
  const fresh = preview?.preparation_version === application.version;
  const filled = !!preview?.filled_fields?.length;
  return <section className="employer-form"><h3>Open the employer application</h3><p className="muted">Use a Greenhouse or Ashby job URL, or a Lever URL ending in /apply. The browser reads the form, then fills known contact fields and your original PDF. Employer account and verification steps require your attention.</p>
    <form onSubmit={async e => { e.preventDefault(); setConfirmed(false); await onInspect(application.id, url.trim()); }}><label>Employer application URL<input type="url" required value={url} disabled={busy} placeholder="https://job-boards.greenhouse.io/company/jobs/12345" onChange={e => { setUrl(e.target.value); setConfirmed(false); }} /></label><Button className="button" type="submit" variant="secondary" label="Inspect application form" isDisabled={busy || !valid} /></form>
    {preview && <div className="employer-preview"><span className="eyebrow">OBSERVED EMPLOYER PAGE</span><h4>{preview.title || 'Title unavailable — verify in the browser'}</h4><a href={preview.url} target="_blank" rel="noreferrer" className="source-link">Review employer page <ArrowUpRight size={13} /></a>{!fresh && <p className="alert warning">Your packet changed. Inspect the form again before filling.</p>}
      {filled ? <p className="employer-filled"><CheckCircle2 size={16} />Filled for your review: {preview.filled_fields?.map(s => s.replaceAll('_', ' ')).join(', ')}. Nothing submitted.</p> : <><h4>Supported fields to fill</h4>{preview.fill_plan.length ? <ul>{preview.fill_plan.map((field, i) => <li key={i}>{field.label || field.field.replaceAll('_', ' ')}</li>)}</ul> : <p className="muted">No supported fields have answers ready. Update the packet or complete the form manually.</p>}</>}
      {!!preview.missing_fields.length && <><h4>Still needs your answer</h4><ul>{preview.missing_fields.map((field, i) => <li key={i}>{field.label || 'Unlabeled field'} — {field.reason}</li>)}</ul></>}
      {!filled && <><label className="employer-confirm"><input type="checkbox" checked={confirmed} disabled={busy || !fresh} onChange={e => setConfirmed(e.target.checked)} /><span>I checked that this employer page is for {application.job.company}’s {application.job.title} role.</span></label><Button className="button" label="Fill supported fields" variant="primary" isDisabled={busy || !fresh || !confirmed || !preview.fill_plan.length} onClick={() => onFill(application.id, preview.fingerprint, confirmed)} /></>}
      <p className="muted">Filling puts your contact details and base resume on the employer’s site. Custom questions stay for your review. This action never clicks Next or Submit.</p>
    </div>}
  </section>;
}

export function ApplicationsWorkspace({ mode = 'dashboard', data, busy, onPrepare, onProfile, onEvent, onRefresh, onInspect, onFill, onApprove }: {
  onApprove?: (review: ApplicationReview) => Promise<boolean>;
  mode?: 'dashboard' | 'test'; data: ApplicationsData; busy: boolean; onPrepare: (jobId: string, documentId: string) => Promise<boolean>;
  onProfile: (profile: Profile) => Promise<boolean>; onEvent: (id: string, body: unknown) => Promise<boolean>;
  onRefresh: (id: string, expectedVersion: number, documentId?: string) => Promise<boolean>;
  onInspect?: (id: string, url: string) => Promise<boolean>; onFill?: (id: string, fingerprint: string, employerConfirmed: boolean) => Promise<boolean>;
}) {
  const [jobId, setJobId] = useState('');
  const [documentId, setDocumentId] = useState('');
  const [selected, setSelected] = useState('');
  const jobs = data.jobs.filter(job => job.review_status !== 'blocked' && job.availability !== 'closed');
  const applications = data.applications || [];
  const application = applications.find(a => a.id === selected) || applications[0];
  const chosenJob = jobId || jobs[0]?.id || '';
  const chosenDocument = documentId || data.documents[0]?.id || '';
  return <div className="applications-workspace">
    {mode === 'dashboard' && onApprove && <section className="panel"><h2>Ready for your review</h2>
      {data.application_reviews?.length ? data.application_reviews.map(review =>
        <details key={review.draft_version} className="application-detail">
          <summary>{review.job.title} · {review.job.company}</summary>
          <a className="source-link" href={review.page_url} target="_blank" rel="noreferrer">Employer application <ArrowUpRight size={14} /></a>
          {review.criteria_match && review.criteria_match.total > 0 && <details>
            <summary>Matches your criteria · {review.criteria_match.met} of {review.criteria_match.total}</summary>
            <dl>{review.criteria_match.items.map(item => <div key={item.criterion}>
              <dt>{item.criterion.replaceAll('_', ' ')} · {item.status}</dt><dd>{item.detail}
                {item.job_evidence && <blockquote>{item.job_evidence}</blockquote>}</dd>
            </div>)}</dl>
          </details>}
          <h3>Observed form answers</h3>
          <dl>{review.fields.filter(f => f.type !== 'radio' || f.checked).map(f => <div key={f.index}>
            <dt>{f.label}</dt><dd>{f.type === 'radio' ? f.option_label : f.type === 'checkbox' ? (f.checked ? 'Yes' : 'No') : f.value || 'Left blank'}{f.needs_review && <small> · {f.review_reason}</small>}</dd>
          </div>)}</dl>
          {!!review.model_assessments?.length && <details><summary>Model-proposed answers and evidence</summary>
            {review.model_assessments.map(a => <div key={a.question}><h4>{a.question}</h4><p>{a.answer}</p>
              <p>{a.explanation}</p>{a.evidence.map(e => <blockquote key={e.source_id + e.quote}>{e.quote} <cite>{e.source_id}</cite></blockquote>)}
            </div>)}
          </details>}
          <details><summary>Resume · {review.resume_name}</summary><p style={{whiteSpace:'pre-wrap'}}>{review.resume_text}</p></details>
          {review.cover_letter_text && <details><summary>Prepared cover letter</summary><p style={{whiteSpace:'pre-wrap'}}>{review.cover_letter_text}</p></details>}
          <p>Attached on the form: {review.attachments.join(', ')}</p>
          <Button label={review.approval_pending ? 'Retry approved submission' : 'Approve and submit this application'} variant="primary" className="button"
            isDisabled={busy} onClick={() => onApprove(review)} />
        </details>) : <p>No applications are waiting for approval.</p>}
    </section>}
    {mode === 'dashboard' && <><div className="tracker-stats">{lines.map(line => <div key={line.key}><span>{line.label}</span><strong>{data.application_tracker?.totals[line.key] || 0}</strong></div>)}<div><span>No response yet</span><strong>{data.application_tracker?.no_response || 0}</strong><small>Pending {data.application_tracker?.no_response_days || 14}+ days</small></div></div>
    <TrackerChart tracker={data.application_tracker} /></>}
    {mode === 'test' && <details className="panel" open><summary>Base-resume application test</summary><div className="application-setup-grid"><ApplicationProfile profile={data.application_profile} busy={busy} onSave={onProfile} /><section className="panel application-prepare"><div className="feedback-heading"><FileText size={19} /><h2>Try one application</h2></div><p className="muted">Choose a discovered job and preserve a copy of the resume you want to use. No rewriting is required.</p><form onSubmit={async e => { e.preventDefault(); await onPrepare(chosenJob, chosenDocument); }}><label>Job<select value={chosenJob} onChange={e => setJobId(e.target.value)} disabled={busy || !jobs.length}>{!jobs.length && <option value="">Find jobs first</option>}{jobs.map(job => <option key={job.id} value={job.id}>{job.company} · {job.title}</option>)}</select></label><label>Base resume<select value={chosenDocument} onChange={e => setDocumentId(e.target.value)} disabled={busy || !data.documents.length}>{!data.documents.length && <option value="">Upload a resume in Materials</option>}{data.documents.map(doc => <option key={doc.id} value={doc.id}>{doc.name}</option>)}</select></label><Button className="button" label="Review application" type="submit" variant="primary" isDisabled={busy || !chosenJob} /><p className="muted">Local preparation · no model cost · nothing submitted</p></form></section></div></details>}
    {mode === 'dashboard' && <section className="panel"><h2>Submitted applications</h2><p className="muted">Applications appear here after submission is recorded. Discovery results and preparation are kept out of your totals.</p><div style={{overflowX:'auto'}}><table className="cost-table"><thead><tr><th>Role</th><th>Company</th><th>Status</th><th>Last update</th></tr></thead><tbody>{applications.filter(a=>a.events?.some(e=>e.status==='submitted')).map(a=><tr key={a.id}><td>{a.job.title}</td><td>{a.job.company}</td><td>{labels[a.status] || a.status}</td><td>{a.events.length ? stamp(a.events[a.events.length-1].occurred_at) : '—'}</td></tr>)}</tbody></table></div>{!applications.some(a=>a.events?.some(e=>e.status==='submitted'))&&<p>No submitted applications yet.</p>}<p className="muted">Confirmed submissions update automatically. Inbox updates are not connected yet.</p></section>}
    {mode === 'test' && applications.length > 0 && <details className="panel" open><summary>Current application test</summary><label>Test<select value={application?.id || ''} onChange={e=>setSelected(e.target.value)}>{applications.map(a=><option key={a.id} value={a.id}>{a.job.company} · {a.job.title}</option>)}</select></label>{application && <ApplicationDetail key={`${application.id}:${application.version}:${application.status}`} application={application} documents={data.documents} busy={busy} onEvent={onEvent} onRefresh={onRefresh} onInspect={onInspect} onFill={onFill}/>}</details>}

  </div>;
}

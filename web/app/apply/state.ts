import type { FinderRun, JobSnapshot, PostingLevel, Ranking, Skill } from '../types';

export type Value = string | string[] | null;
export type Field = {id: string; name?:string; label: string; type: string; raw_type?:string; required: boolean; survey?: boolean; alternative_group?: string; upload_accept?: string;
  options: {value: string; label: string}[]; section?: string; description?: string};
export type Answer = {value: Value; source: string; reason: string; needs_review: boolean;
  evidence?: {quote?: string; source_kind?:string; source_ref?:string; source_url?:string; id?:string; finder_id?:number}[]};
export type Card = {has_form?: boolean; finder_id: number; version: number; deferred_at?:string; status: string; reason: string; offline?: boolean; cost_usd?: number; held_usd?: number;
  job: Ranking & {duplicate_company?: boolean; score?: number | null; brief?: string; company_summary?: string; role_summary?: string; required_skills?: Skill[]; preferred_skills?: Skill[];
    posting_level?: PostingLevel; weekly_focus?: number; previous_listing?: string;
    pay_estimate?: {range: string; employers: string[]};
    company_type?: string | null; company_size?: string | null; title: string; company: string; location: string; url: string; employer_url?: string; ats?: string; web_fill_supported?: boolean; employment_type?: string;
    salary?: string; overall?: number | null; band?: string; snapshot?: JobSnapshot & {role_overview?: string; work_arrangement?: string};
    description?: string | null; posted_at?: string; remote_status?: string}; letter?: string; form?: {fields: Field[]}; answers?: Record<string, Answer>;
  attachments?: Record<string,string>; resume_source_name?: string | null; flags?: string[]; letter_field_ids?: string[];
  letter_mode?: 'none' | 'blank' | 'pdf' | 'text' | null;
  review_question_ids?: string[];
  personal_choice_ids?: string[];
  eligibility_handoffs?: string[];
  note_draft_ids?: string[];
  review_snapshot?: string;
  partial_fill_supported?: boolean;
  missing?: string[][];
  draft_pending?: boolean;
  letter_needs_review?: boolean; screenshot?: string;
  captcha?: 'image_challenge' | 'image_challenge_cleared' | 'none_visible' | null;
  accepted_at?:string; missing_labels?:string[][]; readback?: {id:string; label:string; status:string; value:Value}[]};
export type FoundJob = {id:number; company:string; title:string; status:string; excluded?:boolean};
export type SearchRun = Pick<FinderRun, 'id' | 'status' | 'pool_count' | 'target_count'>;
export type Deck = {version?:string; cards: Card[]; pipeline?: PipelineItem[]; counts: Record<string,number>; cost_usd:number; unprepared:number;
  weekly?: {monday:string; found:number; picked:number; limit:number; daily_limit?:number; revision:number};
  clearable_count?:number; found_jobs?:FoundJob[]; finder_run?:SearchRun|null; submit_enabled:boolean; placeholder_files?:boolean; workday_draft_only?:boolean};
export function hasValue(value: Value | undefined) {
  return Array.isArray(value) ? value.length > 0 : Boolean(value?.trim());
}
export function fieldSummary(fields: Field[], values: Record<string,Value>) {
  const visible = fields.filter(f => f.type !== 'hidden');
  const filled = visible.filter(f => hasValue(values[f.id]));
  const groups = new Set(filled.map(f => f.alternative_group || f.id));
  const missing = visible.filter(f => f.required && !groups.has(f.alternative_group || f.id));
  return {total:visible.length, filled:filled.length, missing};
}
export function sourceLabel(a: Answer) {
  if (!a.value) return a.needs_review ? 'Needs you' : 'Skipped';
  if (a.source === 'review draft' || a.source === 'required draft') return 'Draft · Needs review';
  if (a.source === 'standing rule') return 'Standing rule';
  if (a.source === 'profile.interview') return 'Interview answer';
  if (a.source === 'profile.response') return 'Interview draft';
  if (a.source === 'job_answer') return a.reason.includes('survey') ? 'Standard answer' : 'Your answer';
  if (a.source === 'document') return 'Base resume';
  if (a.evidence?.some(e => e.source_kind === 'resume') && a.source.startsWith('profile.')) return 'Resume fact';
  if (a.source === 'answer memory' || a.source === 'saved_answer') return 'Answer memory';
  if (a.source === 'eligibility proposal') return 'Eligibility draft';
  if (a.source === 'requirement proposal') return 'Your requirements preference';
  if (a.source === 'workplace proposal') return 'Draft from your preferences';
  if (a.source === 'salary estimate') return 'Salary estimate · Review before applying';
  if (a.source === 'source proposal') return 'Suggested job board';
  if (a.source === 'acknowledgement proposal') return 'Review employer acknowledgement';
  if (['choice proposal','export status proposal','export follow-up proposal'].includes(a.source)) return 'Proposed choice';
  if (['model draft', 'model', 'model cache'].includes(a.source)) return 'Model draft';
  if (a.source === 'profile draft' || a.source === 'experience draft' || a.source === 'profile.experience_years' && a.needs_review) return 'Draft from your background';
  if (a.source === 'letter template') return 'Letter template';
  return 'Standard answer';
}

export type PipelineItem = Pick<Card, 'draft_pending' | 'status' | 'missing_labels' | 'screenshot' | 'readback' | 'accepted_at' | 'captcha'> & {
  handoff?: {id:string; kind:'focus' | 'code' | 'link'};
  has_readback?: boolean; id?: string; finder_id?: number; reason?: string; can_prepare_workday?: boolean;
  can_retry_preparation?: boolean; retry_at?: string | null; search_id?: string;
  job: {title?: string; company?: string; url?: string; employer_url?: string; ats?: string; web_fill_supported?: boolean};
};

export const pipelineGroups = ['To review', 'Fill in progress', 'Approved, filled as a dry run (not submitted)',
  'Needs attention / manual', 'Skipped', 'Submission unconfirmed', 'Submitted'] as const;

export function incompleteCheck(item: PipelineItem) {
  return item.status === 'needs_manual' && (item.captcha === 'image_challenge' ||
    item.reason?.includes('CAREER_WORKDAY_XVFB') || item.reason?.includes('CAREER_BROWSER_HEADED'));
}

export function pipelineStage(item: PipelineItem): {group: typeof pipelineGroups[number]; status: string} | undefined {
  const {status, job} = item;
  if (status === 'closed') return {group: 'Skipped', status: 'Posting closed'};
  if (status === 'submitted') return {group: 'Submitted', status: 'Submitted'};
  if (status === 'submission_unconfirmed') return {group: 'Submission unconfirmed', status: 'Possibly submitted'};
  if (status === 'rejected_by_user' || status === 'skipped') return {group: 'Skipped', status: 'Skipped'};
  if (status === 'dry_run_filled') {
    if (item.missing_labels?.length) return {group: 'Needs attention / manual', status: 'Dry run filled with gaps (not submitted)'};
    return {group: 'Approved, filled as a dry run (not submitted)', status: 'Filled, not submitted (dry run)'};
  }
  if (status === 'awaiting_answer') return {group:'To review', status:'Workday needs your answer'};
  if (status === 'filling') return {group: 'Fill in progress', status: 'Approved · fill in progress'};
  if (status === 'captcha_pending') return {group: 'Needs attention / manual', status: 'Security check needed'};
  if (status === 'awaiting_verification') return {group: 'Needs attention / manual', status: 'Workday verification required'};
  if (incompleteCheck(item)) {
    return {group: 'Needs attention / manual', status: 'Security check incomplete'};
  }
  if (status === 'verification_pending' && boardName(job) === 'Greenhouse') {
    return {group: 'Needs attention / manual', status: 'Email verification required'};
  }
  if (['needs_manual', 'unsupported', 'needs_input', 'blocked', 'verification_pending'].includes(status)
      || (['ready', 'needs_you', 'prepared', 'ready_for_review'].includes(status) && !supportsFill(job))) {
    return {group: 'Needs attention / manual', status: 'Needs attention / manual'};
  }
  if (['ready', 'needs_you', 'preparing', 'prepared', 'ready_for_review'].includes(status)) {
    return {group: 'To review', status: status === 'preparing' ? 'Preparing' : 'To review'};
  }
}

const boards = [
  {name: 'Greenhouse', domains: ['greenhouse.io']},
  {name: 'Ashby', domains: ['ashbyhq.com']},
  {name: 'Lever', domains: ['lever.co']},
  {name: 'Workday', domains: ['myworkdayjobs.com', 'workday.com']},
  {name: 'iCIMS', domains: ['icims.com']},
  {name: 'SmartRecruiters', domains: ['smartrecruiters.com']},
  {name: 'Indeed', domains: ['indeed.com']},
  {name: 'LinkedIn', domains: ['linkedin.com']},
  {name: 'Glassdoor', domains: ['glassdoor.com']},
  {name: 'ZipRecruiter', domains: ['ziprecruiter.com']},
  {name: 'Job aggregator', domains: ['freehire.me']},
];
const aggregators = new Set(['Indeed', 'LinkedIn', 'Glassdoor', 'ZipRecruiter', 'Job aggregator']);

export function postingLink(job: PipelineItem['job']) {
  for (const value of [job.employer_url, job.url]) {
    if (!value) continue;
    try {
      const url = new URL(value);
      if (['https:', 'http:'].includes(url.protocol) && !url.username && !url.password) return url;
    } catch { /* Try the original posting if the saved destination is invalid. */ }
  }
}

export function boardName(job: PipelineItem['job']) {
  const host = postingLink(job)?.hostname;
  const board = boards.find(b => b.domains.some(d => host === d || host?.endsWith('.' + d)));
  const saved = boards.find(b => b.name.toLowerCase() === job.ats?.toLowerCase());
  return board?.name ?? (job.employer_url && host ? host : saved?.name ?? host) ?? 'Unknown job board';
}

const adapters = new Set(['Greenhouse', 'Ashby', 'Lever', 'Workday']);
export const supportsFill = (job: PipelineItem['job']) =>
  job.web_fill_supported ?? adapters.has(boardName(job));

export function companySiteUrl(item: PipelineItem) {
  const board = boardName(item.job);
  if (adapters.has(board) || aggregators.has(board) || incompleteCheck(item)) return;
  if (!item.job.employer_url && item.job.ats?.toLowerCase() === 'aggregator') return;
  if (['verification_pending', 'captcha_pending', 'awaiting_verification', 'submission_unconfirmed'].includes(item.status)) return;
  return postingLink(item.job)?.href;
}

export const reviewable = (card: Card) => card.status === 'awaiting_answer' ||
  (['ready', 'needs_you'].includes(card.status) && supportsFill(card.job) &&
    (boardName(card.job) === 'Workday' ? !!card.form || card.has_form !== undefined : card.has_form ?? !!card.form?.fields.length));

export function reviewStack(cards: Card[]) {
  const ready = cards.filter(reviewable);
  const waiting = ready.filter(card => card.status === 'awaiting_answer')
    .sort((a,b) => (a.deferred_at ?? '').localeCompare(b.deferred_at ?? ''));
  return [...ready.filter(card => card.status !== 'awaiting_answer'), ...waiting];
}

export function activityReason(item: PipelineItem) {
  const reason = item.reason ?? '';
  if (/\b(?:CAREER_|[A-Z_]+_API_KEY|uv run|npm run|npx |python3? |playwright install|Traceback |HTTP 5\d\d\b)/.test(reason)) return '';
  return reason;
}

export function preparationIssue(item: PipelineItem) {
  const reason = activityReason(item);
  if (reason.includes('HTTP 429')) return 'The job board limited requests. Try again later.';
  if (reason.includes('Dry run blocked the Ashby upload')) return 'The dry run couldn’t check the attachment. Retry to refresh the form.';
  if (reason.includes('upload or resume parsing failure')) return 'The employer couldn’t read the résumé. Check the PDF before retrying.';
  if (reason.includes('could not be verified against the approved card')) return 'The employer’s form may have changed. Retry to review the latest questions.';
  if (!reason || /^Prepare stopped/.test(reason)) return 'We couldn’t read the application form. Retry or check the posting.';
  return reason;
}

export function followUpStep(item: PipelineItem) {
  if (item.status === 'captcha_pending') return activityReason(item) || 'Solve the CAPTCHA in the open browser. This application will resume automatically.';
  if (item.status === 'submission_unconfirmed') return 'Check for an employer receipt before applying again.';
  if (item.status === 'awaiting_verification') return activityReason(item) || 'Complete verification to continue this application.';
  if (item.status === 'verification_pending' && boardName(item.job) === 'Greenhouse') {
    return 'Check your email for a submission receipt before continuing on Greenhouse.';
  }
  if (item.status === 'verification_pending') return 'Check the employer’s confirmation before taking further action.';
  if (incompleteCheck(item)) {
    return activityReason(item) || 'The security check stopped. Check for a receipt before trying again.';
  }
  if (item.can_retry_preparation) return preparationIssue(item);
  if (!postingLink(item.job)) return 'Find this role on the employer’s careers site to continue manually.';
  const board = boardName(item.job);
  if (board === 'Workday' && item.reason?.includes('email verification')) return 'Verify your email with Workday and continue on the employer site.';
  if (item.status === 'needs_input') return 'Answer the outstanding questions to continue preparation.';
  if (board === 'Workday') return 'Open the Workday posting and sign in yourself if prompted.';
  if (aggregators.has(board) || item.job.ats?.toLowerCase() === 'aggregator') {
    return 'Open the listing and follow its application link to the employer.';
  }
  if (item.missing_labels?.length) return 'Open the employer form and complete the missing required answers listed below.';
  return `Open the posting on ${board} and complete the form manually.`;
}

export const formatManualAnswers = (answers: Record<string, string>) =>
  Object.entries(answers).map(([label, value]) => label + ' — ' + value).join('\n');

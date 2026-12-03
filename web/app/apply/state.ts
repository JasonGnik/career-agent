import type { JobSnapshot } from '../types';

export type Value = string | string[] | null;
export type Field = {id: string; name?:string; label: string; type: string; required: boolean; alternative_group?: string;
  options: {value: string; label: string}[]; section?: string; description?: string};
export type Answer = {value: Value; source: string; reason: string; needs_review: boolean;
  evidence?: {quote?: string; source_kind?:string; id?:string; finder_id?:number}[]};
export type Card = {finder_id: number; version: number; status: string; reason: string; offline?: boolean; cost_usd?: number; held_usd?: number;
  job: {title: string; company: string; location: string; url: string; employer_url?: string; ats?: string; employment_type?: string;
    salary?: string; overall?: number; band?: string; description?: string; snapshot?: JobSnapshot;
    posted_at?: string; remote_status?: string}; letter?: string; form?: {fields: Field[]}; answers?: Record<string, Answer>;
  attachments?: Record<string,string>; flags?: string[]; letter_field_ids?: string[]; proof_id?: string | null;
  letter_needs_review?: boolean; already_applied?: string; screenshot?: string;
  accepted_at?:string; missing_labels?:string[][]; readback?: {id:string; label:string; status:string; value:Value}[]};
export type Deck = {cards: Card[]; pipeline?: PipelineItem[]; counts: Record<string,number>; cost_usd:number; unprepared:number;
  submit_enabled:boolean; placeholder_files?:boolean};
export const reviewable = (c: Card) => ['ready','needs_you'].includes(c.status) && boardName(c.job) !== 'Workday';
export function fieldSummary(fields: Field[], values: Record<string,Value>) {
  const visible = fields.filter(f => f.type !== 'hidden');
  const present = (f: Field) => Array.isArray(values[f.id]) ? values[f.id]!.length > 0 : Boolean(String(values[f.id] ?? '').trim());
  const filled = visible.filter(present);
  const groups = new Set(filled.map(f => f.alternative_group || f.id));
  const missing = visible.filter(f => f.required && !groups.has(f.alternative_group || f.id));
  return {total:visible.length, filled:filled.length, missing};
}
export function sourceLabel(a: Answer) {
  if (!a.value) return a.needs_review ? 'Needs you' : 'Skipped';
  if (a.source === 'job_answer') return a.reason.includes('survey') ? 'Standard answer' : 'Your answer';
  if (a.source === 'document') return 'Base resume';
  if (a.evidence?.some(e => e.source_kind === 'resume') && a.source.startsWith('profile.')) return 'Resume fact';
  if (a.source === 'answer memory' || a.source === 'saved_answer') return 'Answer memory';
  if (a.source === 'model draft') return 'Model draft';
  if (a.source === 'letter template') return 'Letter template';
  return 'Standard answer';
}

export type PipelineItem = Pick<Card, 'status' | 'missing_labels' | 'screenshot' | 'readback' | 'accepted_at'> & {
  id?: string; finder_id?: number; reason?: string;
  job: {title?: string; company?: string; url?: string; employer_url?: string; ats?: string};
};

export const pipelineGroups = ['To review', 'Fill in progress', 'Approved, filled as a dry run (not submitted)',
  'Needs attention / manual', 'Skipped', 'Submitted'] as const;

export function pipelineStage(item: PipelineItem): {group: typeof pipelineGroups[number]; status: string} | undefined {
  const {status, job} = item;
  if (status === 'submitted') return {group: 'Submitted', status: 'Submitted'};
  if (status === 'rejected_by_user' || status === 'skipped') return {group: 'Skipped', status: 'Skipped'};
  if (status === 'dry_run_filled') {
    if (item.missing_labels?.length) return {group: 'Needs attention / manual', status: 'Dry run filled with gaps (not submitted)'};
    return {group: 'Approved, filled as a dry run (not submitted)', status: 'Filled, not submitted (dry run)'};
  }
  if (status === 'filling') return {group: 'Fill in progress', status: 'Approved · fill in progress'};
  if (['needs_manual', 'unsupported', 'needs_input', 'blocked', 'verification_pending'].includes(status)
      || (['ready', 'needs_you'].includes(status) && boardName(job) === 'Workday')) {
    return {group: 'Needs attention / manual', status: 'Needs attention / manual'};
  }
  if (['ready', 'needs_you', 'preparing', 'prepared', 'ready_for_review'].includes(status)) {
    return {group: 'To review', status: status === 'preparing' ? 'Preparing' : 'To review'};
  }
}

const boardNames: Record<string, string> = {greenhouse: 'Greenhouse', ashby: 'Ashby', lever: 'Lever',
  workday: 'Workday', smartrecruiters: 'SmartRecruiters', icims: 'iCIMS'};

export function boardName(job: PipelineItem['job']) {
  const ats = job.ats?.toLowerCase() ?? '';
  if (Object.hasOwn(boardNames, ats)) return boardNames[ats];
  try {
    const host = new URL(job.employer_url || job.url || '').hostname;
    const board = host.match(/(?:^|\.)(greenhouse|ashbyhq|lever|myworkdayjobs|workday|smartrecruiters|icims)\.(?:com|io|co)$/)?.[1];
    return boardNames[board === 'ashbyhq' ? 'ashby' : board === 'myworkdayjobs' ? 'workday' : board ?? ''] ?? 'Other';
  } catch {
    return 'Other';
  }
}

export function followUpStep(item: PipelineItem) {
  if (boardName(item.job) === 'Workday') return 'Continue manually on Workday and handle the employer account yourself.';
  if (['Greenhouse', 'Ashby', 'Lever'].includes(boardName(item.job)) && ['ready', 'needs_you'].includes(item.status)) {
    return 'Review the card and approve a dry-run fill when the answers are ready.';
  }
  return 'Continue manually on the employer site.';
}

export const formatManualAnswers = (answers: Record<string, string>) =>
  Object.entries(answers).map(([label, value]) => label + ' — ' + value).join('\n');

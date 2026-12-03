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
export type Deck = {cards: Card[]; counts: Record<string,number>; cost_usd:number; unprepared:number;
  submit_enabled:boolean; placeholder_files?:boolean};
export const reviewable = (c: Card) => ['ready','needs_you'].includes(c.status) && c.job.ats !== 'workday';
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

export const needsFollowUp = (c: Card) =>
  ['needs_manual', 'unsupported'].includes(c.status) ||
  (['ready', 'needs_you'].includes(c.status) && c.job.ats === 'workday') ||
  (c.status === 'dry_run_filled' && !!c.missing_labels?.length);

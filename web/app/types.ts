export type ApplicationEvent = {
  id: string; status: string; occurred_at: string; note?: string; origin?: string;
  evidence?: { kind: string; classification?: string; text?: string; url?: string | null } | null;
};
export type Application = {
  id: string;
  job_id: string;
  job: { title: string; company: string; url?: string; salary?: string | null };
  status: string;
  version: number;
  events: ApplicationEvent[];
  cost_usd?: number; screenshot?: string; accepted_at?: string;
  submitted_at?: string | null;
  updated_at?: string;
  created_at?: string;
};
export type AppState = { application_tracker?: {daily?: {date:string; dry_run_filled:number; submitted:number}[];cost_usd?:number}; applications: Application[] };

export type ProfileValue = string | number | boolean | null | ProfileValue[] | { [key: string]: ProfileValue };
export type ProfileFact = {
  id: string; category: string; key: string; value: ProfileValue;
  source_kind: 'resume' | 'linkedin' | 'interview' | 'user_edit';
  source_ref: string; quote: string; confidence: number;
  status: 'active' | 'superseded' | 'conflict' | 'declined';
  created_at: string; updated_at: string;
};
export type CandidateProfile = { facts: ProfileFact[]; conflicts: Record<string, string[]> };
export type FinderRules = {
  locations: {tiers: string[][]};
  work_modes: string[];
  travel: {cut_above: string; rank_lower_above: string; read_range_as: string};
  years: {experience: number; stretch: number; read_range_as: string} | null;
  management_experience?: 'none' | 'informal_lead' | 'managed_1_4' | 'managed_5_plus';
  skills?: string[];
  domains?: string[];
  levels: {keep: string[]; family_limits: {family: string; max_level: string}[]};
  families: {wanted: string[]; nearby: string[]; excluded: string[]; unlisted_action: string};
  pay: {minimum_annual_usd: number};
  work_authorization: {status: string; needs_sponsorship: boolean} | null;
  clearance: {held: string; will_obtain: boolean} | null;
  degree: {held: string; equivalent_experience_ok: boolean} | null;
  employment_types: string[];
  posting_age: string;
  skip: string[];
  company_history_tags: string[];
  excluded_companies: string[];
  ranking: {order: string[]};
};
export type FinderCriteria = {
  family_mode: 'auto' | 'manual';
  search_titles: Record<string, string[]>;
  role_list: string[]; role_categories: string[]; custom_roles: string[];
  rule_profile: FinderRules; auto_apply_only: boolean; routes: string[]; seed_boards?: string[];
};
export type RuleOption = {const: string; title: string; description?: string};
export type RuleCatalog = Record<'place' | 'mode' | 'level' | 'travel_bucket' | 'range_reading' | 'job_family' |
  'management_experience' | 'unlisted_action' | 'authorization_status' | 'clearance_level' | 'degree_level' | 'employment_type' |
  'skip_status' | 'posted_window' | 'rank_key' | 'history_tag', {oneOf: RuleOption[]}>;
export type FinderOptions = {
  roles: Record<string, string[]>; routes: Record<string, string>;
  rule_schema: {$defs: RuleCatalog};
};
export type FinderProfile = {
  resume_name: string | null; imported_at: string | null; updated_at: string | null; counts: Record<string, number>;
  facts: { id: string; key: string; value: unknown; quote: string }[];
};
export type FinderStatus = { live_enabled: boolean; ready: boolean; run_cap_usd: number; message: string };
export type FinderCheck = { criterion: string; met: boolean | null; note: string; source: 'model' | 'rules' };
export type JobSnapshot = {
  company_about?: string | null;
  pay: string;
  pay_note?: string | null;
  experience: string;
  duties: string[];
  required: string[];
  preferred: string[];
  education: string | null;
};
export type Ranking = {
  company_history_tags?: string[];
  saved_in_other_searches?: string[];
  rank_score?: number | null;
  rank_reason?: string | null;
};
export type PostingLevel = { level: string; evidence: string; people_manager: boolean };
export type Skill = { label: string; evidence: string; reason: string; status: 'matched' | 'gap' | 'neutral' };
export type FinderJob = Ranking & {
  posting_level?: PostingLevel;
  brief?: string; required_skills?: Skill[]; preferred_skills?: Skill[];
  ats?: string; employer_url?: string;
  company_token?: string | null;
  posting_flag?: boolean | null;
  summary: string; criteria_checks: FinderCheck[]; mismatch_flag: string | null;
  salary: string | null; employment_type: string | null; remote_status: string | null;
  id: number; title: string; company: string; location: string; posted_at: string | null;
  url: string; route: string;
  scores: Record<'technical' | 'experience' | 'behavioral' | 'career', number> | null;
  overall: number | null; band: string | null; strengths: string[]; gaps: string[];
  eligibility_unverified: boolean | null;
  description?: string | null;
  snapshot?: JobSnapshot | null;
  status: 'new' | 'saved' | 'skipped'; feedback: 'yes' | 'no' | null;
};
export type FinderOutcome = {
  title_matched?: number; reason_counts?: Record<string, number>;
  scanned: number; judged: number; saved: number; cost_usd: number;
  feeds: number; failed_feeds: number; top_reasons: string[];
};
export type FinderRun = {
  selections?: FinderCriteria | null;
  pool_count?: number | null;
  preview?: Pick<FinderJob, 'company' | 'title' | 'posting_level'> | null;
  preparation?: {found:number; picked:number} | null;
  outcome?: FinderOutcome | null;
  id: string; status: 'queued' | 'running' | 'completed' | 'partial' | 'failed' | 'interrupted';
  message: string; target_count: number; target_roles?: string[]; routes: string[];
};
export type FinderCounts = {
  scanned: number; judge_invalid: number; jobs_found: number; dedupe_skips: number; filter_rejects: number; judged: number; unique: number;
  passed_filter: number; good_saved: number;
  llm_usd: number; held_usd: number;
};
export type FinderEvent = {
  posting_level?: PostingLevel;
  posting_flag?: boolean; id: number; kind: string; route?: string; title_variant?: string; progress?: FinderCounts;
  board?: string; board_token?: string; http_status?: number | null;
  scanned?: number; title_matches?: number; company?: string; job_title?: string; job_id?: number; position?: number;
  location?: string; overall_score?: number | null; truncated?: boolean; ranked_count?: number; stop_reason?: string;
  titles?: string[]; fallback?: boolean; reason?: string; error_type?: string; cost_usd?: number;
  routes?: Record<string, FinderCounts>; overall?: FinderCounts;
};
export type FinderEvents = { run: FinderRun; events: FinderEvent[]; has_more: boolean };

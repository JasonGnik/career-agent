export type JobFit = {
  score?: number | null;
  label: 'strong_match' | 'stretch' | 'poor_fit' | 'needs_review' | string;
  reasons: string[];
  version?: string;
  evidence?: unknown;
};
export type Job = {
  employment_type?: string | null;
  salary_min?: number | null;
  salary_max?: number | null;
  salary_period?: string | null;
  salary_currency?: string | null;
  fit?: JobFit;
  fit_tier?: 'fit' | 'stretch' | 'out';
  judgment?: { score: number; reason: string };
  stretch_evidence?: string[];
  stretch_gaps?: string[];
  match_label?: string;
  preference_tradeoffs?: string[];
  review_status?: string;
  review_reason?: string;
  review_notes?: string[];
  observed_at?: string;
  last_checked_at?: string | null;
  assessed_at?: string;
  source_observed_at?: string;
  reason?: string;
  evidence_quote?: string;
  unknowns?: string[];
  id: string;
  title: string;
  company: string;
  location: string;
  description: string;
  url: string | null;
  source: string;
  availability: string;
  first_seen_at: string;
  source_posted_at: string | null;
  filter_checks?: { filter: string; status: string; detail: string; importance?: string }[]
};

export type ApplicationEvent = {
  id: string; status: string; occurred_at: string; note?: string; origin?: string;
  evidence?: { kind: string; text: string; url?: string | null } | null;
};
export type Application = {
  id: string;
  job_id: string;
  job: { title: string; company: string; url?: string };
  status: string;
  version: number;
  events: ApplicationEvent[];
  cost_usd?: number; screenshot?: string; accepted_at?: string;
  submitted_at?: string | null;
  updated_at?: string;
  created_at?: string;
};
export type AppState = { application_tracker?: {daily?: {date:string; dry_run_filled:number; submitted:number}[];cost_usd?:number}; applications: Application[]; jobs: Job[]; application_reviews: ApplicationReview[] };

export type ApplicationReview = {
  criteria_match?: CriteriaMatch;
  packet_version?: string;
  application_id: string;
  job_id: string;
  job: { title: string; company: string };
  draft_version: string;
  page_url: string;
  fields: { index: number; label: string; type: string; value: string; checked?: boolean; option_label?: string; needs_review?: boolean; review_reason?: string }[];
  model_assessments: { question: string; answer: string; explanation: string; evidence: { source_id: string; quote: string }[] }[];
  resume_name: string;
  resume_text: string;
  attachments: string[];
  cover_letter_text?: string | null;
  approval_pending: boolean;
};

export type ProfileValue = string | number | boolean | null | ProfileValue[] | { [key: string]: ProfileValue };
export type ProfileFact = {
  id: string; category: string; key: string; value: ProfileValue;
  source_kind: 'resume' | 'linkedin' | 'interview' | 'user_edit';
  source_ref: string; quote: string; confidence: number;
  status: 'active' | 'superseded' | 'conflict' | 'declined';
  created_at: string; updated_at: string;
};
export type CandidateProfile = { facts: ProfileFact[]; conflicts: Record<string, string[]> };
export type InterviewQuestion = { id: string; category: string; prompt: string; needs_clarification: boolean };
export type CriteriaMatch = {
  met: number; total: number;
  items: { criterion: string; status: 'met' | 'miss' | 'unknown'; detail: string; job_evidence: string | null }[];
};

export type TailoringClaim = { kind: string; text: string; fact_ids: string[]; grounded: boolean;
  basis?: 'candidate' | 'employer' | 'motivation'; verdict?: 'supported' | 'unsupported'; types?: string[]; reason?: string };
type LineGrounding = { fact_ids: string[]; claims: TailoringClaim[]; grounded: boolean; flags: string[] };
export type ResumeLine = LineGrounding & { text: string; section: string };
type DiffStatus = 'unchanged' | 'reworded' | 'reordered' | 'dropped' | 'added';
export type ResumeChange = LineGrounding & {
  status: DiffStatus; section: string; before: string | null; after: string | null;
  verdict?: string;
  attempts?: { attempt: number; after: string; fact_ids: string[]; verdict: string; reason: string; claims: TailoringClaim[] }[];
  old_index: number | null; new_index: number | null; keywords_hit: string[];
};
export type TailoredResume = {
  requirement_map?: { status: string; counts: Record<'evidenced' | 'undersold' | 'lacks' | 'unknown', number>;
    requirements: { quote: string; state: string; priority: string; reason: string; fact_ids: string[]; base_indices: number[] }[] };
  base_lines: ResumeLine[]; lines: ResumeLine[]; diff: ResumeChange[];
  keywords: Record<string, number>; missing_keywords: string[]; coverage: { before: number; after: number };
  summary: Record<DiffStatus, number>; flags: string[];
};
export type GroundedLetter = {
  text: string; paragraphs: string[]; flags: string[];
  instructions?: { state?: string; quotes?: string[] };
  attempts?: { paragraph_index: number; sentence_index: number; attempt: number; text: string;
    fact_ids: string[]; verdict: string; reason: string; omitted_reason?: string; claims: TailoringClaim[] }[];
  sentences: (LineGrounding & { text: string; paragraph_index: number; verdict?: string;
    kind: 'interest' | 'qualification' | 'employer' | 'motivation' })[];
};
export type PacketAnswer = {
  label: string; required: boolean; alternative_group: string; value: string | string[] | null;
  source: string; evidence: ProfileFact[]; needs_review: boolean; reason: string; confidence: number;
};
export type ReviewPacket = {
  feedback_base?: string;
  fit_score?: number | null;
  job_id: string; job: Pick<Job, 'title' | 'company' | 'description' | 'url'> & { requirements: string | string[] | null };
  source_resume_id: string; source_resume_sha256: string; input_hash: string; content_hash: string; draft_version: string;
  resume: TailoredResume; cover_letter: GroundedLetter; criteria: CriteriaMatch;
  evidence: Record<string, Pick<ProfileFact, 'key' | 'value' | 'source_ref' | 'quote' | 'confidence'> & { source_kind: ProfileFact['source_kind'] | 'posting' }>;
  form: { ats: 'ashby' | 'greenhouse' | 'lever'; board: string; job_id: string; title: string; apply_url: string;
    source_url: string; country: string; locations: string[]; fields: { id: string; name: string; label: string;
      type: string; required: boolean; options: { label: string; value: string }[] }[] } | null;
  answers: Record<string, PacketAnswer>; answer_coverage: { answered_required: number; required_fields: number; field_coverage: number } | null;
  review_focus: 'resume' | 'cover_letter' | 'answers' | 'job' | null; review_focus_reason: string;
  resume_format: 'pdf' | 'docx'; file_hashes: Record<'resume.pdf' | 'resume.docx', string> & Partial<Record<'cover-letter.pdf' | 'cover-letter.docx', string>>;
};

export type PacketHead = { job_id: string; packet_version: string; attempt_status: string | null };

export type FinderCriteria = {
  role_list: string[]; role_categories: string[]; custom_roles: string[]; cities: string[]; workplace: string[];
  remote_regions: string[]; experience_levels: string[];
  auto_apply_only?: boolean; prefer_startups: boolean; salary_min: number; posted_within_days: number | null; preferred_posting_days?: number | null; target_count: number; routes: string[];
};
export type FinderOptions = {
  roles: Record<string, string[]>; cities: string[]; workplace: string[];
  remote_regions: Record<string, string[]>; experience_levels: string[];
  posted_within: Record<string, number | null>; routes: Record<string, string>;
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
export type FinderJob = {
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
  status: 'new' | 'saved'; feedback: 'yes' | 'no' | null;
};
export type FinderOutcome = {
  title_matched?: number; reason_counts?: Record<string, number>;
  scanned: number; judged: number; saved: number; cost_usd: number;
  feeds: number; failed_feeds: number; top_reasons: string[];
};
export type FinderRun = {
  outcome?: FinderOutcome | null;
  id: string; status: 'queued' | 'running' | 'completed' | 'partial' | 'failed' | 'interrupted';
  message: string; target_count: number; target_roles?: string[]; routes: string[];
};
export type FinderCounts = {
  scanned: number; judge_invalid: number; jobs_found: number; dedupe_skips: number; filter_rejects: number; judged: number; unique: number;
  passed_filter: number; good_saved: number;
  llm_usd: number; search_usd: number; held_usd: number;
};
export type FinderEvent = {
  posting_flag?: boolean; id: number; kind: string; route?: string; title_variant?: string; progress?: FinderCounts;
  board?: string; board_token?: string; http_status?: number | null;
  scanned?: number; title_matches?: number; company?: string; job_title?: string; job_id?: number; position?: number;
  location?: string; overall_score?: number | null; truncated?: boolean; ranked_count?: number; stop_reason?: string;
  titles?: string[]; fallback?: boolean; reason?: string; error_type?: string; cost_usd?: number;
  routes?: Record<string, FinderCounts>; overall?: FinderCounts;
};
export type FinderEvents = { run: FinderRun; events: FinderEvent[]; has_more: boolean };

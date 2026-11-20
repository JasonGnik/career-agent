import type { JobFit, FeedbackRecord, LearningReview } from './feedback';
import type { ApplicationsData } from './applications';
export type Preferences = {
  locations: string[] | null; industry_options: string[] | null; search_note: string;
  must_have: string[] | null; salary_target: number | null; discovery_target: 5 | 10 | 20;
  target_roles: string; location: string; remote: 'preferred' | 'required' | 'any'; constraints: string;
  keywords: string; excluded_keywords: string; experience_levels: string[]; employment_types: string[]; workplace_types: string[];
  radius_miles: number | null; posted_within_days: number | null; salary_min: number | null; salary_currency: string;
  companies: string; excluded_companies: string; industries: string; unknown_policy: 'include_flagged' | 'exclude';
  source_domains: string[]; boards: string[]; weekly_target: number; search_days: number; timezone: string;
};
export type Memory = { id: string; text: string; source_id: string; kind: string; excerpt?: string; agent?: string; status?: string };
export type Episode = { id: string; summary: string; created_at: string; agent: string };
export type TraceEvent = { id: number; kind: string; created_at: string; payload: Record<string, unknown> };
export type Job = { fit?: JobFit; match_label?: string; preference_tradeoffs?: string[]; review_status?: string; review_reason?: string; review_notes?: string[]; observed_at?: string; last_checked_at?: string | null; assessed_at?: string; source_observed_at?: string; reason?: string; evidence_quote?: string; unknowns?: string[]; id: string; title: string; company: string; location: string; description: string; url: string | null; source: string; availability: string; first_seen_at: string; source_posted_at: string | null; filter_checks?: { filter: string; status: string; detail: string; importance?: string }[] };
export type Assessment = { job_id: string; category: string; explanation: string; evidence_ids: string[]; gaps: string[]; constraint_status: string };
export type ResearchCitation = { source_id: string; url: string; quote: string; title?: string; fetched_at?: string };
export type ResearchReport = { identity?: { status: string; observed_company_url?: string | null; note: string }; status: string; agent: string; job_id: string; company: string; checked_at: string; findings: { category: string; claim: string; citations: ResearchCitation[] }[]; contacts: { name: string; role: string; company: string; profile_url: string; relationship: string; citations: ResearchCitation[] }[]; unknowns: string[]; sources: { id: string; url: string; title?: string }[] };
export type ExperimentBudget = { current_milestone?: { authorization_id: string; authorized_usd: number; actual_usd: number; remaining_usd: number } | null; cap_usd: number; actual_usd: number; reserved_usd: number; remaining_usd: number; status: string; paused_reason?: string | null };
export type Run = { review_status?: string; review_reason?: string; writing_report?: WritingReport; deferred?: { source_id: string; title: string; url: string; reason: string; origin: string; inspected?: boolean }[]; discovery_funnel?: { leads: number; pages_read: number; accepted: number; rejected: number; unreviewed: number }; rejections?: { source_id: string; title: string; url: string; reason: string; origin: string }[]; report?: ResearchReport; job?: Job; parent_run_id?: string; depends_on?: string; goal?: { browser_posting_reads_remaining?: number; target_count: number; accepted_count: number; remaining_count: number; searches_remaining: number; read_batches_remaining: number; decisions_remaining: number }; stop_reason?: string; result_type?: string; cost?: { estimated_usd: number; reserved_usd: number; unsettled_calls: number; charges: { id: string; reserved: number; actual: number | null }[] }; id: string; agent: string; status: string; created_at: string; source: string; summary: string; assessments: Assessment[]; jobs?: Job[]; duration_ms?: number; evaluation?: Record<string, string>; stale: boolean; snapshot?: { facts: Memory[]; documents?: { id: string; name: string }[] } };
export type Agent = { id: string; name: string; implemented: boolean; purpose: string; inputs: string[]; tools: string[]; outputs: string[]; evals: string[]; status: string; model: string; version: string };
export type AgentDetail = Agent & { memory: { shared_semantic: Memory[]; agent_semantic: Memory[]; procedural: Memory[]; episodic: Episode[] }; system_prompt: string; skill: string; configuration?: { configuration_kind: string; prompt_path: string; model_key: string }; limits: Record<string, number | string | boolean> };
export type Provider = { model_ready?: boolean; model_missing?: string[]; search_provider: string; search_key_present: boolean; ready: boolean; configured: boolean; key_present: boolean; model: string; missing: string[]; run_cap: number; total_cap: number };
export type AppState = ApplicationsData & { feedback?: (FeedbackRecord & { id: string })[]; learning_reviews?: LearningReview[]; fit_replays?: {id: string;count: number;counts: Record<string,number>;cost_usd:number;searches:number}[]; materials?: Material[]; campaigns?: Campaign[]; writing_runs?: Run[]; experiment_budget?: ExperimentBudget | null; preferences: Preferences; jobs: Job[]; runs: Run[]; agents: Agent[]; provider: Provider; documents: { id: string; name: string; characters: number }[]; usage: { actual: number; held: number } };

export type Material = {
  id: string; base_id?: string; material_id?: string; version: number; name: string;
  kind: 'resume' | 'cover_letter' | 'resume_variant' | 'cover_letter_base'; text: string;
  role_family?: string; created_at?: string; updated_at?: string;
};
export type MaterialInput = {
  name: string; kind: 'resume' | 'cover_letter'; text: string; role_family?: string;
  base_id?: string; expected_version?: number;
};
export type CampaignJob = {
  job_id: string; job_snapshot?: Job; title?: string; company?: string; status: string; reason?: string; research_warnings?: string[];
  writing_run_id?: string; company_run_id?: string; recruiter_run_id?: string;
};
export type Campaign = {
  id: string; status: string; source: string; max_results: number; created_at: string;
  reused_runs?: number; cover_letter?: boolean; company_research?: boolean; recruiter_research?: boolean;
  discovery_run_id?: string; jobs: CampaignJob[]; summary?: string; stop_reason?: string;
  cost?: { estimated_usd: number; reserved_usd?: number; unsettled_calls?: number };
};
export type CampaignInput = {
  source: string; max_results: number; cover_letter: boolean;
  company_research: boolean; recruiter_research: boolean;
};

export type WritingCitation = { source_id: string; quote: string; source_kind: string };
export type WritingReport = {
  diffs?: { resume: string; cover_letter: string }; no_resume_changes?: boolean; status: 'draft_ready' | 'incomplete'; resume_text: string; cover_letter_text: string | null;
  base_resume_text: string; base_cover_letter_text: string | null;
  resume_base?: { source_id: string; name: string; version: number };
  cover_letter_base?: { source_id: string; name: string; version: number } | null;
  changes: { document: 'resume' | 'cover_letter'; before: string; after: string; reason: string; citations: WritingCitation[] }[];
  citations: WritingCitation[]; unknowns: string[]; review_required: boolean; grounding: string;
};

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

export type TailoringClaim = { kind: string; text: string; fact_ids: string[]; grounded: boolean };
type LineGrounding = { fact_ids: string[]; claims: TailoringClaim[]; grounded: boolean; flags: string[] };
export type ResumeLine = LineGrounding & { text: string; section: string };
type DiffStatus = 'unchanged' | 'reworded' | 'reordered' | 'dropped' | 'added';
export type ResumeChange = LineGrounding & {
  status: DiffStatus; section: string; before: string | null; after: string | null;
  old_index: number | null; new_index: number | null; keywords_hit: string[];
};
export type TailoredResume = {
  base_lines: ResumeLine[]; lines: ResumeLine[]; diff: ResumeChange[];
  keywords: Record<string, number>; missing_keywords: string[]; coverage: { before: number; after: number };
  summary: Record<DiffStatus, number>; flags: string[];
};
export type GroundedLetter = {
  text: string; paragraphs: string[]; flags: string[];
  sentences: (LineGrounding & { text: string; paragraph_index: number; kind: 'interest' | 'qualification' })[];
};
export type PacketAnswer = {
  label: string; required: boolean; alternative_group: string; value: string | string[] | null;
  source: string; evidence: ProfileFact[]; needs_review: boolean; reason: string; confidence: number;
};
export type ReviewPacket = {
  job_id: string; job: Pick<Job, 'title' | 'company' | 'description' | 'url'> & { requirements: string | string[] | null };
  source_resume_id: string; source_resume_sha256: string; input_hash: string; content_hash: string; draft_version: string;
  resume: TailoredResume; cover_letter: GroundedLetter; criteria: CriteriaMatch;
  evidence: Record<string, Pick<ProfileFact, 'key' | 'value' | 'source_kind' | 'source_ref' | 'quote' | 'confidence'>>;
  form: { ats: 'ashby' | 'greenhouse' | 'lever'; board: string; job_id: string; title: string; apply_url: string;
    source_url: string; country: string; locations: string[]; fields: { id: string; name: string; label: string;
      type: string; required: boolean; options: { label: string; value: string }[] }[] } | null;
  answers: Record<string, PacketAnswer>; answer_coverage: { answered_required: number; required_fields: number; field_coverage: number } | null;
  review_focus: 'resume' | 'cover_letter' | 'answers' | 'job' | null; review_focus_reason: string;
  resume_format: 'pdf' | 'docx'; file_hashes: Record<'resume.pdf' | 'resume.docx' | 'cover-letter.pdf', string>;
};

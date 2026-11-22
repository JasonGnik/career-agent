import type { FinderCriteria, FinderJob, FinderProfile } from '../../app/types';

export const criteria: FinderCriteria = { target_roles: ['Engineer'], seed_titles: ['Forward Deployed Engineer'],
  locations: ['Chicago'], remote_ok: true, remote_regions: ['US'], max_years_required: 4, posted_within_days: 30, target_count: 5,
  excluded_title_terms: [], candidate_notes: '', salary_min: null,
  per_branch_search_budget: 1, must_have_keywords: ['SQL'], dealbreakers: [], backlog_cap: 40,
  recency_bonus: 5, tavily_credit_usd: .008, enabled_routes: ['greenhouse_site_search','ashby_site_search'] };
export const opening: FinderJob = { id: 1, company: 'Sample Co', title: 'Forward Deployed Engineer', location: 'Chicago',
  remote_status: 'hybrid', posted_at: '2026-11-08', salary: '$165–185k', employment_type: 'Full-time',
  url: 'https://job-boards.greenhouse.io/sample/jobs/1', route: 'greenhouse_site_search', score: 86, tier: 'stretch',
  reason: 'Relevant deployment work.', summary: 'Deploy software with clinic customers.',
  mismatch_flag: 'SQL · Only listed as optional.', status: 'new', feedback: null,
  criteria_checks: [{ criterion: 'Location and remote work', met: true, source: 'rules', note: 'Chicago' },
    { criterion: 'SQL', met: false, source: 'model', note: 'Only listed as optional.' },
    { criterion: 'Up to 4 years required', met: null, source: 'rules', note: 'No definite minimum stated' }] };

export const profile: FinderProfile = { resume_name: 'resume.txt', imported_at: '2026-11-01T12:00:00Z',
  updated_at: '2026-11-01T12:00:00Z', counts: { skills: 1 },
  facts: [{id: 'a', key: 'skills.sql', value: 'SQL', quote: 'SQL'}] };

import type { FinderCriteria, FinderOptions, FinderJob, FinderProfile } from '../../app/types';

// Small API fixture. The live catalog comes entirely from GET /finder/options.
export const options: FinderOptions = {
  roles: {'Forward Deployed Engineer': ['Forward Deployed Engineer', 'Deployment Engineer'], 'Data Analyst': ['Data Analyst']},
  cities: ['Chicago, IL', 'New York, NY'], workplace: ['On-site', 'Hybrid', 'Remote'],
  remote_regions: {US: ['US'], 'US & Canada': ['US','Canada'], Anywhere: []},
  experience_levels: ['Entry', 'Associate'], preferences: ['No heavy travel'],
  posted_within: {'Any time': null, 'Past week': 7}, routes: {greenhouse_site_search: 'Greenhouse', ashby_site_search: 'Ashby'},
};
export const criteria: FinderCriteria = {role_categories: ['Forward Deployed Engineer'], custom_roles: [], cities: ['Chicago, IL'],
  workplace: ['On-site','Hybrid'], remote_regions: ['US'], experience_levels: [], preferences: [], note: '',
  salary_min: 0, posted_within_days: null, target_count: 20, routes: Object.keys(options.routes),
  per_branch_search_budget: 2, backlog_cap: 40, recency_bonus: 5, tavily_credit_usd: .008};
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

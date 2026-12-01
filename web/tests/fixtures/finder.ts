import type { FinderCriteria, FinderOptions, FinderJob, FinderProfile } from '../../app/types';

// Small API fixture. The live catalog comes entirely from GET /finder/options.
export const options: FinderOptions = {
  roles: {'Forward Deployed Engineer': ['Forward Deployed Engineer', 'Deployment Engineer'], 'Data Analyst': ['Data Analyst']},
  cities: ['Chicago, IL', 'New York, NY', 'San Francisco Bay Area', 'Austin, TX'], workplace: ['On-site', 'Hybrid', 'Remote'],
  remote_regions: {US: ['US'], 'US & Canada': ['US','Canada'], Anywhere: []},
  experience_levels: ['Entry', 'Associate'],
  posted_within: {'Any time': null, 'Past week': 7}, routes: {greenhouse_site_search: 'Greenhouse', ashby_site_search: 'Ashby',
    freehire_search: 'Freehire', linkedin_guest_search: 'LinkedIn guest'},
};
export const criteria: FinderCriteria = {role_list: Object.keys(options.roles), role_categories: ['Forward Deployed Engineer'],
  custom_roles: [], cities: ['Chicago, IL'], workplace: ['On-site','Hybrid','Remote'], remote_regions: ['US'], experience_levels: [],
  prefer_startups: false, salary_min: 0, posted_within_days: null, target_count: 20, routes: ['freehire_search']};
export const opening: FinderJob = { id: 1, company: 'Sample Co', title: 'Forward Deployed Engineer', location: 'Chicago',
  remote_status: 'hybrid', posted_at: '2026-11-08', salary: '$165–185k', employment_type: 'Full-time',
  url: 'https://job-boards.greenhouse.io/sample/jobs/1', route: 'freehire_search', overall: 82, band: 'Strong Fit',
  scores: {technical: 90, experience: 70, behavioral: 90, career: 80}, eligibility_unverified: true,
  strengths: ['Customer deployment experience.'], gaps: ['Clinical experience is unclear.'], summary: 'Deploy software with clinic customers.',
  mismatch_flag: 'SQL · Only listed as optional.', status: 'new', feedback: null,
  criteria_checks: [{ criterion: 'Location and remote work', met: true, source: 'rules', note: 'Chicago' },
    { criterion: 'SQL', met: false, source: 'model', note: 'Only listed as optional.' },
    { criterion: 'Up to 4 years required', met: null, source: 'rules', note: 'No definite minimum stated' }] };

export const profile: FinderProfile = { resume_name: 'resume.txt', imported_at: '2026-11-01T12:00:00Z',
  updated_at: '2026-11-01T12:00:00Z', counts: { skills: 1 },
  facts: [{id: 'a', key: 'skills.sql', value: 'SQL', quote: 'SQL'}] };

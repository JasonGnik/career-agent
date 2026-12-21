import type { FinderCriteria, FinderOptions, FinderJob, FinderProfile } from '../../app/types';

function choices(values: Record<string, string>) {
  return {oneOf: Object.entries(values).map(([value, title]) => ({const: value, title}))};
}

export const options: FinderOptions = {
  roles: {'Forward Deployed Engineer': ['Forward Deployed Engineer', 'Deployment Engineer'], 'Data Analyst': ['Data Analyst']},
  routes: {ats_board_seed: 'Startup ATS boards',
    freehire_search: 'Freehire', linkedin_guest_search: 'LinkedIn guest'},
  rule_schema: {$defs: {
    place: choices({chicago_il:'Chicago, IL', new_york_ny:'New York, NY', austin_tx:'Austin, TX',
      remote_us:'Remote (US)', san_francisco_bay_area:'San Francisco Bay Area', remote_worldwide:'Remote (anywhere)'}),
    mode: choices({on_site:'On-site', hybrid:'Hybrid', remote:'Remote'}),
    level: choices({entry_level:'Entry level', associate:'Associate'}),
    management_experience: choices({none:'None', informal_lead:'Informal lead',
      managed_1_4:'Managed 1–4 people', managed_5_plus:'Managed 5+ people'}),
    travel_bucket: choices({t0_10:'0–10%', t11_25:'11–25%', t41_60:'41–60%', t61_100:'61–100%'}),
    range_reading: choices({low_end:'Low end', high_end:'High end'}),
    job_family: choices({data_analyst:'Data analyst', sales_engineer:'Sales engineer'}),
    unlisted_action: choices({rank_lower:'Keep and rank lower'}),
    authorization_status: choices({work_visa_holder:'Work visa holder'}),
    clearance_level: choices({none:'None', secret:'Secret'}),
    degree_level: choices({associate:'Associate degree'}),
    employment_type: choices({full_time:'Full-time', temporary:'Temporary'}),
    skip_status: choices({seen:'Already seen', declined:'Declined', applied:'Applied'}),
    history_tag: choices({seen_before:'Seen before', applied_before:'Applied before'}),
    posted_window: choices({any:'Any time', d7:'7 days'}),
    rank_key: choices({family_stance:'Wanted family first', location_tier:'Preferred place first', higher_pay:'Higher pay first'}),
  }},
};
export const criteria: FinderCriteria = {
  family_mode: 'auto', search_titles: {'Forward Deployed Engineer': options.roles['Forward Deployed Engineer']},
  role_list: Object.keys(options.roles), role_categories: ['Forward Deployed Engineer'],
  custom_roles: [], auto_apply_only: true, routes: ['freehire_search'],
  rule_profile: {
    locations: {tiers: [['chicago_il'], ['remote_us']]}, work_modes: ['on_site', 'hybrid', 'remote'],
    travel: {cut_above: 't61_100', rank_lower_above: 't61_100', read_range_as: 'low_end'},
    years: null, levels: {keep: ['entry_level', 'associate'], family_limits: []},
    families: {wanted: [], nearby: [], excluded: [], unlisted_action: 'rank_lower'},
    pay: {minimum_annual_usd: 0}, work_authorization: null, clearance: null, degree: null,
    employment_types: ['full_time', 'temporary'], posting_age: 'any', skip: ['declined', 'applied'],
    company_history_tags: ['applied_before'], excluded_companies: [], ranking: {order: ['family_stance', 'location_tier']},
  },
};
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

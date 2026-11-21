import { createHash } from 'node:crypto';
import type { Page } from '@playwright/test';
import type {
  Application, ApplicationEvent, ApplicationReview, CriteriaMatch, InterviewQuestion, Job,
  ProfileFact, ResumeLine, ReviewPacket,
} from '../../app/types';

// Only Playwright loads these fictional records. Every URL points to a reserved test domain.
export type CardKind = 'clear' | 'resume' | 'job' | 'stretch';
type Options = { order?: CardKind[]; unpinned?: boolean; uncertain?: boolean };
const stamp = '2026-11-20T14:00:00Z';
const hash = (text: string) => createHash('sha256').update(text).digest('hex');
const roles = [
  ['Sample Co', 'Forward Deployed Engineer'],
  ['Northwind Labs', 'Implementation Engineer'],
  ['Harbor & Co', 'Customer Engineer'],
] as const;
const originals = [
  'Designed scheduling software for clinic teams.',
  'Led on-site installation with customer staff.',
  'Led rollout of a scheduling tool to 12 clinic teams.',
  'Trained clinic teams on the new workflow.',
];
const documentId = hash('synthetic-base-resume');

export function makePacket(kind: CardKind, index: number) {
  const [company, title] = roles[index % roles.length];
  const postingId = String(101 + index);
  const job_id = 'greenhouse:sample:' + postingId;
  const url = 'https://careers.example.test/sample/jobs/' + postingId;
  const travel = kind === 'job' ? 30 : 20;
  const description = `Deploy ${company}’s software on-site with clinic teams. Up to ${travel}% travel.`;
  const job: Job = {
    id: job_id, title, company, url, description, location: 'Chicago / Remote', availability: 'open',
    source: 'greenhouse', first_seen_at: '2026-11-09T12:00:00Z', source_posted_at: '2026-11-08T12:00:00Z',
    salary_min: 165000, salary_max: 185000, salary_period: 'annual', salary_currency: 'USD', employment_type: 'Full-time',
    fit: { label: 'strong_match', reasons: ['Customer-site work at your $160k+ target, starting in two weeks.'] },
    fit_tier: 'fit',
    ...(kind === 'stretch' && {
      fit_tier: 'stretch', judgment: { score: 2, reason: 'On-site rollout experience overlaps.' },
      stretch_evidence: ['resume-fact-1'], stretch_gaps: ['Owning a full implementation independently'],
    }),
  };

  const evidence: ReviewPacket['evidence'] = {};
  const base_lines: ResumeLine[] = originals.map((text, index) => {
    const id = 'resume-fact-' + index;
    evidence[id] = { key: 'experience.clinic-tools.bullet.' + index, value: text, source_kind: 'resume',
      source_ref: documentId, quote: text, confidence: 1 };
    return { text, section: 'Experience', fact_ids: [id], claims: [{ kind: 'qualification', text, fact_ids: [id], grounded: true }],
      flags: [], grounded: true };
  });
  const resumeFocus = kind === 'resume';
  // Copy as the backend's claim-level check writes it: line 0 shows its base wording because
  // the suggested rewrite escalated 'Designed' to 'Led'; line 2 shows an accepted rewording.
  const flags = resumeFocus
    ? ["Kept the original wording. The suggested rewrite was not used: 'Led' changes the cited action 'Designed'."]
    : [];
  const lines = base_lines.map((base, i) => {
    const rewrite = resumeFocus && i === 2;
    const text = rewrite ? 'Led the rollout of a scheduling tool to 12 clinic teams.' : base.text;
    const factIds = base.fact_ids;
    return { ...base, text, fact_ids: factIds, flags: i === 0 ? flags : [],
      claims: base.claims.map(claim => ({ ...claim, text, fact_ids: factIds })) };
  });
  const diff: ReviewPacket['resume']['diff'] = lines.map((line, i) => ({
    ...line, status: line.text === originals[i] ? 'unchanged' : 'reworded', old_index: i, new_index: i,
    verdict: line.text === originals[i] ? 'source' : 'supported',
    before: originals[i], after: line.text, keywords_hit: line.text.includes('clinic') ? ['clinic'] : [],
  }));
  const criteria: CriteriaMatch = { met: kind === 'job' ? 4 : 5, total: 5, items: [
    { criterion: 'locations', status: 'met', detail: 'Chicago / Remote compared with Chicago, remote.', job_evidence: 'Chicago / Remote' },
    { criterion: 'remote', status: 'met', detail: 'remote compared with remote.', job_evidence: 'remote' },
    { criterion: 'salary_floor', status: 'met', detail: 'Posted maximum 185000 USD vs your annual floor 160000 USD.', job_evidence: '185000 USD annual' },
    { criterion: 'start_date', status: 'met', detail: 'Job start 2026-12-04 vs your earliest date 2026-12-04.', job_evidence: '2026-12-04' },
    { criterion: 'travel_limit', status: kind === 'job' ? 'miss' : 'met', detail: `Travel up to ${travel}% vs your limit 25%.`,
      job_evidence: `Up to ${travel}% travel` },
  ] };
  const emailFact: ProfileFact = { id: 'contact-email', category: 'identity', key: 'identity.email',
    value: 'candidate@example.test', quote: 'candidate@example.test', source_kind: 'resume', source_ref: documentId,
    status: 'active', confidence: 1, created_at: stamp, updated_at: stamp };
  const paragraphs = [`I am applying for the “${title}” opening at “${company}”.`, lines[2].text,
    'I would welcome a conversation about the team’s plans for clinic software.'];
  const sentences: ReviewPacket['cover_letter']['sentences'] = paragraphs.map((text, index) => {
    const basis = index === 0 ? 'employer' : index === 1 ? 'candidate' : 'motivation';
    const ids = index === 0 ? ['posting'] : index === 1 ? lines[2].fact_ids : [];
    return { text, paragraph_index: index, verdict: 'supported', kind: basis === 'candidate' ? 'qualification' : basis,
      flags: [], grounded: true, fact_ids: ids.length ? ids : ['none'],
      claims: [{ text, basis, kind: 'plain', verdict: 'supported', grounded: true, fact_ids: ids }] };
  });
  evidence.posting = { key: 'employer.posting', value: title, source_kind: 'posting', source_ref: url,
    confidence: 1, quote: [title, company, description].join('\n') };
  const fields = [{ id: 'email', name: 'email', label: 'Email', type: 'email', raw_type: 'input_text',
    options: [], file_upload: false, required: true, control_id: '', data_qa: '', section: '', description: '',
    survey: false, accept: '', alternative_group: '' }];
  fields.push({ ...fields[0], id: 'resume', name: 'resume', label: 'Resume', type: 'file', raw_type: 'input_file',
    file_upload: true, accept: '.pdf' });
  const version = hash('materials/' + job_id);
  const packet: ReviewPacket = {
    job_id, job: { title, company, url, description, requirements: ['Clinic software rollouts'] },
    source_resume_id: documentId, source_resume_sha256: hash(originals.join('\n')), input_hash: hash('inputs/' + job_id),
    draft_version: version, content_hash: version,
    resume: { base_lines, lines, diff, flags, keywords: { clinic: 4 }, missing_keywords: [], coverage: { before: 1, after: 1 },
      requirement_map: { status: 'complete', counts: { evidenced: 1, undersold: 0, lacks: 0, unknown: 0 },
        requirements: [{ quote: 'Clinic software rollouts', priority: 'required', state: 'evidenced',
          reason: 'The rollout appears in the base resume.', fact_ids: ['resume-fact-2'], base_indices: [2] }] },
      summary: { unchanged: resumeFocus ? 3 : 4, reworded: resumeFocus ? 1 : 0, added: 0, dropped: 0, reordered: 0 } },
    cover_letter: { paragraphs, flags: [], text: paragraphs.join('\n\n'), sentences },
    evidence, form: { ats: 'greenhouse', board: 'sample', job_id: postingId, title, country: 'United States', locations: ['Chicago'],
      apply_url: url, source_url: 'https://boards-api.example.test/v1/boards/sample/jobs/' + postingId + '?questions=true', fields },
    answers: { email: { value: String(emailFact.value), source: 'profile.email', reason: 'Matched supplied answer.',
      needs_review: false, evidence: [emailFact], confidence: 1, label: 'Email', required: true, alternative_group: '' },
      resume: { value: 'resume', source: 'document', reason: 'resume.pdf', needs_review: false, evidence: [], confidence: 1, label: 'Resume', required: true, alternative_group: '' } },
    answer_coverage: { required_fields: 2, answered_required: 2, field_coverage: 1 }, criteria,
    review_focus: kind === 'clear' || kind === 'stretch' ? null : kind,
    review_focus_reason: kind === 'resume' ? flags[0] : kind === 'job' ? criteria.items[4].detail : 'No section needs priority review.',
    resume_format: 'pdf', file_hashes: { 'resume.pdf': hash(version + 'pdf'), 'resume.docx': hash(version + 'docx'),
      'cover-letter.pdf': hash(version + 'letter') },
  };
  const id = 'app:' + hash(job_id).slice(0, 24);
  const draft_version = hash('verified-employer-form/' + version);
  const review: ApplicationReview = {
    application_id: id, job_id, job: { title, company }, draft_version, packet_version: version,
    page_url: url, fields: fields.map((field, index) => ({
      index, id: field.id, name: field.name, label: field.label, type: field.type, required: field.required,
      value: field.file_upload ? 'resume.pdf' : String(emailFact.value),
      raw_value: field.file_upload ? ['resume.pdf'] : String(emailFact.value),
      sha256: field.file_upload ? packet.file_hashes['resume.pdf'] : null,
    })),
    model_assessments: [], resume_name: 'resume.pdf', resume_text: lines.map(line => line.text).join('\n'),
    cover_letter_text: packet.cover_letter.text, attachments: ['Resume'], approval_pending: false, criteria_match: criteria,
  };
  return { job, packet, review, card: { id, job_id, draft_version, title } };
}

const trackerData: Array<[string, string, number, string[]]> = [
  ['Sample Co', 'Forward Deployed Engineer', 18, ['submitted', 'interview']],
  ['Northwind Labs', 'AI Engineer', 17, ['submitted']],
  ['Harbor & Co', 'Product Engineer', 16, ['submitted', 'rejected']],
  ['Maple Systems', 'Forward Deployed Engineer', 15, ['submitted']],
  ['Brightfield', 'Solutions Engineer', 14, ['submitted', 'interview']],
  ['Fieldwork Co', 'Product Engineer', 13, ['submitted', 'interview', 'rejected']],
  ['Canvas Health', 'Implementation Lead', 12, ['submitted']],
  ['Atlas Health', 'Customer Engineer', 10, ['submitted', 'interview', 'offer']],
];

function application(id: string, job_id: string, title: string, company: string, statuses: string[], day: number): Application {
  const url = 'https://careers.example.test/jobs/' + job_id;
  const events: ApplicationEvent[] = statuses.map((status, index) => {
    const date = day - (statuses.length - index - 1);
    const occurred_at = `2026-11-${String(date).padStart(2, '0')}T13:00:00Z`;
    const common = { id: id + '-event-' + index, status, occurred_at };
    if (status === 'submitted') return { ...common, origin: 'browser_confirmation', run_id: id + '-run',
      note: 'Employer confirmation observed after authorized submission.',
      evidence: { kind: 'browser_confirmation', text: `${company} received your application.`, url } };
    if (status === 'prepared') return { ...common, origin: 'preparation', note: 'Prepared from saved profile.', evidence: null };
    return { ...common, origin: 'user_report', idempotency_key: common.id, note: `Recorded ${status}.`, evidence: null };
  });
  return { id, job_id, job: { title, company, url }, status: statuses.at(-1)!, events, version: 1,
    submitted_at: events.find(event => event.status === 'submitted')?.occurred_at || null,
    created_at: events[0].occurred_at, updated_at: events.at(-1)!.occurred_at };
}

// IDs and prompt formats follow career_interview._role_questions and the PR3 pending-question response.
const interview: InterviewQuestion[] = [
  { id: 'stories.clinic-tools.action', category: 'stories',
    prompt: 'For the story about Implementation Lead at Sample Co, what was the action?' },
  { id: 'stories.clinic-tools.result', category: 'stories',
    prompt: 'For the story about Implementation Lead at Sample Co, what was the result? Include a concrete number if one was measured.' },
  { id: 'criteria.target_roles', category: 'criteria',
    prompt: 'Which roles are you looking for? List titles separated by semicolons.' },
  { id: 'criteria.remote', category: 'criteria',
    prompt: 'Which workplaces would you consider? Choose remote, hybrid, or onsite, or a combination.' },
  { id: 'application.notice_period', category: 'application', prompt: 'What notice period should an application report?' },
].map(question => ({ ...question, needs_clarification: false }));

export async function mockWorkspace(page: Page, options: Options = {}) {
  const records = (options.order ?? ['clear', 'resume', 'job'] as CardKind[]).map(makePacket);
  const cards = records.map(record => record.card);
  const approvals: Array<{ id: string; body: unknown }> = [];
  const writes: string[] = [];
  const attempts = new Map<string, string>();
  let interviewStep = 0;
  const history = trackerData.map(([company, title, day, statuses], index) =>
    application('tracker-' + index, 'historic-' + index, title, company, statuses, day));

  await page.route('**/api/**', async route => {
    const request = route.request();
    const rawPath = new URL(request.url()).pathname;
    const path = decodeURIComponent(rawPath);
    const method = request.method();
    const fail = (status: number, detail: string) => route.fulfill({ status, json: { detail } });
    const reply = (json: unknown) => route.fulfill({ json });
    if (!['GET', 'HEAD'].includes(method)) writes.push(rawPath);

    if (method === 'GET' && path === '/api/review-packets') {
      return reply(records.filter(({ card }) => attempts.get(card.id) !== 'confirmed').map(({ card, packet }) =>
        ({ job_id: card.job_id, packet_version: packet.draft_version, attempt_status: attempts.get(card.id) || null })));
    }
    if (method === 'GET' && path === '/api/state') {
      const pending = records.map(({ job, card }) => application(card.id, job.id, job.title, job.company,
        attempts.get(card.id) === 'confirmed' ? ['prepared', 'submitted'] : ['prepared'], 20));
      return reply({ applications: [...pending, ...history], jobs: records.map(({ job }) => job),
        application_reviews: records.filter(({ card }, i) => !attempts.has(card.id) && !(options.unpinned && i === 0))
          .map(({ review }) => review) });
    }
    if (method === 'GET' && path === '/api/profile/interview/next') {
      return reply(interview.slice(interviewStep));
    }
    if (method === 'POST' && path === '/api/profile/interview/answers') {
      const body = request.postDataJSON();
      const question = interview[interviewStep];
      if (!question || body?.question_id !== question.id || !body.answer?.trim()) return fail(422, 'Invalid interview answer.');
      interviewStep++;
      return reply({ id: 'fact-' + interviewStep, scope: 'local-candidate', category: question.category, key: question.id,
        value: body.answer, source_kind: 'interview', source_ref: question.id, quote: body.answer, confidence: 1,
        status: 'active', created_at: stamp, updated_at: stamp });
    }
    for (const { packet, card } of records) {
      if (method === 'GET' && path === `/api/review-packets/${card.job_id}/history`) {
        return reply({ version: packet.draft_version, versions: [{ id: packet.draft_version, created_at: stamp }], events: [] });
      }
      if (method === 'GET' && path === `/api/jobs/${card.job_id}/review-packet`) return reply(packet);
      if (method === 'POST' && path === `/api/applications/${card.id}/approve`) {
        const body = request.postDataJSON();
        approvals.push({ id: card.id, body });
        if (options.unpinned && card.id === cards[0].id || attempts.has(card.id)
          || body?.job_id !== card.job_id || body?.draft_version !== card.draft_version
          || Object.keys(body).length !== 2) return fail(409, 'This application needs current human approval');
        const uncertain = !!options.uncertain;
        attempts.set(card.id, uncertain ? 'verification_pending' : 'confirmed');
        return reply({ status: uncertain ? 'verification_required' : 'submitted', submitted: !uncertain,
          reason: uncertain ? 'Complete employer verification yourself.' : 'Employer confirmed application sent',
          missing_details: [], submission_attempted: true, steps: [{ action: 'submit_application', label: 'Submit application' }],
          blocker_code: uncertain ? 'human_verification' : null, planner_action: uncertain ? 'await_user' : 'count_confirmed' });
      }
    }
    return fail(404, 'No fixture for ' + method + ' ' + path);
  });
  return { approvals, writes, cards, packets: records.map(r => r.packet) };
}

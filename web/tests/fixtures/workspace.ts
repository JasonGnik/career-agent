import type { Page } from '@playwright/test';
import type { Application, ApplicationEvent, InterviewQuestion } from '../../app/types';

const stamp = '2026-11-19T13:00:00Z';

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

export async function mockWorkspace(page: Page) {
  const writes: string[] = [];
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

    if (method === 'GET' && path === '/api/state') {
      return reply({ applications: history });
    }
    if (method === 'GET' && path === '/api/profile/intake/status') return reply({ started: false });
    if (method === 'GET' && path === '/api/profile/intake') {
      return reply({
        fields: { legal_name: { label: 'Legal name', description: 'First and last name.', group: 'About you', kind: 'text', options: {} } },
        values: {}, issues: {}, missing: ['legal_name'], optional: [], confirmed: false,
      });
    }
    if (method === 'GET' && path === '/api/profile/onboarding') {
      return reply({ questions: [], documents: [], policy: { daily_apply_cap: 10, autonomy_level: 'approve_every' } });
    }
    if (method === 'GET' && path === '/api/profile/onboarding/optional') {
      return reply({ pending: interview.slice(interviewStep), saved: [] });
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
    return fail(404, 'No fixture for ' + method + ' ' + path);
  });
  return { writes };
}

import type { Page } from '@playwright/test';
import type { Application, ApplicationEvent } from '../../app/types';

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

export async function mockWorkspace(page: Page) {
  const writes: string[] = [];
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

    if (method === 'GET' && path === '/api/applications/history') {
      return reply({ applications: history, application_tracker: { no_response: 0, no_response_ids: [] } });
    }
    if (method === 'GET' && path === '/api/profile/intake/status') return reply({ started: false });
    if (method === 'GET' && path === '/api/profile/intake') {
      return reply({
        fields: { legal_name: { label: 'Legal name', description: 'First and last name.', group: 'About you', kind: 'text', options: {} } },
        model: "sample-model", cost_usd: 0, answers: [],
        question: {prompt: "What roles are you going after?", keys: ["target_roles"], index: 1, round: 1, total: 8},
        values: {}, skipped: [], issues: {}, missing: ['legal_name'], optional: [], confirmed: false,
      });
    }
    if (method === 'GET' && path === '/api/profile/onboarding') {
      return reply({ questions: [], documents: [], policy: { daily_apply_cap: 10, autonomy_level: 'approve_every' } });
    }
    return fail(404, 'No fixture for ' + method + ' ' + path);
  });
  return { writes };
}

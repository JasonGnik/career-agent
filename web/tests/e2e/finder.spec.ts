import { expect, test } from '@playwright/test';
import type { FinderCriteria, FinderEvent, FinderJob, FinderRun } from '../../app/types';
import { zero } from '../../app/finder/progress';

test('save Finder criteria, watch a demo and review its ranked openings', async ({ page }) => {
  const routeName = 'lever_site_search';
  let criteria: FinderCriteria = { target_roles: ['Analyst'], seed_titles: ['Analyst'], locations: ['Chicago, IL'],
    remote_ok: true, max_years_required: 3, posted_within_days: null, target_count: 3, per_branch_search_budget: 1,
    must_have_keywords: [], dealbreakers: [], backlog_cap: 40, recency_bonus: 5, tavily_credit_usd: .008,
    enabled_routes: [routeName] };
  let started = false;
  let allowFinish = false;
  let finished = false;
  const run: FinderRun = { id: 'demo', dry_run: true, message: 'Waiting for the local worker',
    status: 'queued', target_count: 2, target_roles: ['Analyst'], routes: [routeName] };
  const good = { ...zero(), jobs_found: 3, unique: 2, passed_filter: 2, dedupe_skips: 1, judged: 2, judged_fit: 2, good_saved: 2 };
  const branch = { route: routeName, title_variant: 'Data Analyst' };
  const job = { ...branch, company: 'Example One', job_title: 'Data Analyst' };
  const found = { ...zero(), jobs_found: 1 };
  const events: FinderEvent[] = [
    { id: 1, kind: 'rewrite_started' },
    { id: 2, kind: 'rewrite', titles: ['Data Analyst'], cost_usd: 0 },
    { id: 3, kind: 'branch_start', ...branch, progress: zero() },
    { id: 4, kind: 'found', ...job, progress: found },
    { id: 5, kind: 'judge', ...job, tier: 'fit', score: 87 },
    { id: 6, kind: 'save', ...job, job_id: 1, position: 1 },
    { id: 7, kind: 'save', ...job, company: 'Example Two', job_id: 2, position: 2 },
    { id: 8, kind: 'branch_stop', ...branch, reason: 'target_reached', progress: good },
    { id: 9, kind: 'rank_started' },
    { id: 10, kind: 'rank', ranked_count: 2 },
    { id: 11, kind: 'summary', routes: { [routeName]: good }, overall: good },
  ];
  let jobs: FinderJob[] = ['Example One', 'Example Two'].map((company, i) => ({
    id: i + 1, company, title: 'Data Analyst', location: 'Remote', posted_at: '2026-11-01',
    url: 'https://example.test/jobs/' + i, route: routeName, reason: 'Reporting experience fits.',
    score: 87, tier: 'fit', status: 'new', feedback: null,
  }));
  const feedback: string[] = [];
  await page.route('**/api/**', async route => {
    const req = route.request();
    const { pathname, searchParams } = new URL(req.url());
    if (pathname === '/api/review-packets') return route.fulfill({ json: [] });
    if (pathname === '/api/finder/criteria') {
      if (req.method() === 'PUT') criteria = req.postDataJSON();
      return route.fulfill({ json: criteria });
    }
    if (pathname.endsWith('/runs/latest')) return route.fulfill({ contentType: 'application/json', body: JSON.stringify(started ? run : null) });
    if (pathname.endsWith('/finder/runs')) {
      expect(req.postDataJSON()).toEqual({ dry_run: true });
      started = true;
      return route.fulfill({ status: 202, json: run });
    }
    if (pathname.endsWith('/demo/events')) {
      const cursor = Number(searchParams.get('after'));
      if (cursor >= 4 && allowFinish) finished = true;
      run.status = finished ? 'completed' : 'running';
      run.message = finished ? 'target reached' : 'Searching';
      return route.fulfill({ json: { run, events: events.filter(e => e.id > cursor && (finished || e.id <= 4)), has_more: false } });
    }
    if (pathname.endsWith('/backlog')) {
      expect(searchParams.get('dry_run')).toBe('true');
      return route.fulfill({ json: finished ? jobs : [] });
    }
    if (pathname.endsWith('/feedback')) {
      expect(searchParams.get('dry_run')).toBe('true');
      const id = Number(pathname.split('/').at(-2));
      const label = req.postDataJSON().feedback;
      feedback.push(label);
      jobs = label === 'no' ? jobs.filter(job => job.id !== id)
        : jobs.map(job => job.id === id ? { ...job, feedback: 'yes', status: 'saved' } : job);
      return route.fulfill({ json: { id, feedback: label, status: label === 'yes' ? 'saved' : 'skipped' } });
    }
    return route.abort();
  });
  await page.goto('/');
  await page.getByRole('link', { name: 'Finder', exact: true }).click();
  await page.locator('summary').filter({ hasText: 'Search criteria' }).click();
  await page.getByLabel('Target jobs').fill('2');
  await expect(page.getByRole('button', { name: 'Run demo' })).toBeDisabled();
  await page.getByRole('button', { name: 'Save criteria' }).click();
  await expect(page.getByText('Criteria saved.')).toBeVisible();
  expect(criteria.target_count).toBe(2);
  await page.getByRole('button', { name: 'Run demo' }).click();
  const graph = page.getByRole('group', { name: 'Finder run graph' });
  await expect(graph.getByRole('region', { name: 'Query rewrite' })).toContainText('Data Analyst');
  const branchCard = graph.getByRole('article', { name: 'Data Analyst · Lever' });
  await expect(branchCard).toHaveAttribute('data-state', 'active');
  const activity = page.getByRole('list', { name: 'Job decisions, newest first' });
  await expect(activity.getByRole('listitem').first()).toContainText('Found Example One');
  allowFinish = true;
  await expect(activity.getByRole('listitem').first()).toContainText('Saved #2');
  await expect(graph.getByRole('region', { name: 'Rank', exact: true })).toContainText('2 jobs ranked');
  await graph.getByRole('link', { name: 'View ranked jobs' }).click();
  await expect(page).toHaveURL(/#finder-backlog$/);
  await expect(page.getByRole('table', { name: 'Route comparison' })).toContainText('Lever');
  const first = page.getByRole('article', { name: 'Data Analyst at Example One' });
  await expect(first.getByRole('heading', { name: 'Demo posting' })).toBeVisible();
  await expect(first.getByRole('heading', { name: 'Demo judgment' })).toBeVisible();
  await expect(branchCard).toHaveAttribute('data-state', 'stopped');
  await expect(branchCard.getByText('target reached', { exact: true })).toBeVisible();
  await expect(branchCard.locator('dt').filter({ hasText: 'Dupes' }).locator('+ dd')).toHaveText('1');
  await first.getByRole('button', { name: 'Yes', exact: true }).click();
  await expect(first.getByRole('button', { name: 'Yes · saved' })).toBeDisabled();
  const second = page.getByRole('article', { name: 'Data Analyst at Example Two' });
  await second.getByRole('button', { name: 'No', exact: true }).click();
  await expect(second).toHaveCount(0);
  await page.reload();
  await expect(first.getByRole('button', { name: 'Yes · saved' })).toBeDisabled();
  expect(feedback).toEqual(['yes', 'no']);
});

import { expect, test, type Page } from '@playwright/test';
import { criteria, opening } from '../fixtures/finder';
import { zero } from '../../app/finder/progress';
import type { FinderEvent, FinderJob, FinderRun } from '../../app/types';

async function mockFinder(page: Page, live: boolean) {
  const state = { started: false, finish: false, labels: [] as string[] };
  const run: FinderRun = { id: 'search', status: 'running', target_count: 2, message: 'Searching', routes: criteria.enabled_routes };
  const rows: FinderJob[] = [opening, { ...opening, id: 2, title: 'Implementation Engineer' }];
  const counts = { ...zero(), good_saved: 1, jobs_found: 3, unique: 2, passed_filter: 2 };
  const events: FinderEvent[] = [
    { id: 1, kind: 'rewrite', titles: ['Engineer'] },
    { id: 2, kind: 'save', route: opening.route, title_variant: 'Engineer', company: opening.company,
      job_title: opening.title, progress: counts },
    { id: 3, kind: 'rank_started' }, { id: 4, kind: 'summary', overall: counts, routes: { [opening.route]: counts } },
  ];
  await page.route('**/api/finder/**', async route => {
    const req = route.request();
    const { pathname, searchParams } = new URL(req.url());
    expect(searchParams.has('dry_run')).toBe(false);
    if (pathname.endsWith('/status')) return route.fulfill({ json: { live_enabled: live, ready: live, run_cap_usd: .75, message: '' } });
    if (pathname.endsWith('/criteria')) return route.fulfill({ json: criteria });
    if (pathname.endsWith('/latest')) return route.fulfill({ contentType: 'application/json', body: JSON.stringify(state.started ? run : null) });
    if (pathname.endsWith('/runs')) {
      expect(req.postDataJSON()).toEqual({ criteria: { ...criteria, target_count: 2 } });
      state.started = true;
      return route.fulfill({ status: 202, json: { ...run, status: 'queued' } });
    }
    if (pathname.endsWith('/events')) {
      if (state.finish) run.status = 'completed';
      return route.fulfill({ json: { run, events: events.filter(e => e.id > Number(searchParams.get('after'))
        && (state.finish || e.id <= 2)), has_more: false } });
    }
    if (pathname.endsWith('/backlog')) return route.fulfill({ json: state.finish ? rows : [] });
    if (pathname.endsWith('/feedback')) {
      const id = Number(pathname.split('/').at(-2)), label = req.postDataJSON().feedback;
      state.labels.push(id + ':' + label);
      const index = rows.findIndex(j => j.id === id);
      if (label === 'yes') rows[index] = { ...rows[index], status: 'saved', feedback: 'yes' };
      else rows.splice(index,1);
      return route.fulfill({ json: { id, feedback: label } });
    }
    return route.abort();
  });
  return state;
}

test('Find jobs shows progress and reviews one posting at a time with Y and S', async ({page}) => {
  const state = await mockFinder(page,true);
  await page.goto('/finder');
  await expect(page.getByText('Spend cap $0.75 per run')).toBeVisible();
  await page.getByLabel('Target jobs').fill('2');
  await page.getByRole('button',{name:'Find jobs'}).click();
  await expect(page.getByRole('heading',{name:'Finding jobs'})).toBeVisible();
  await expect(page.getByText('Lever · 1',{exact:true})).toBeVisible();
  await expect(page.getByRole('status')).toContainText('saved Sample Co, Forward Deployed Engineer');
  await expect(page.getByRole('table')).toHaveCount(0);
  await page.getByText('Details',{exact:true}).click();
  await expect(page.getByRole('table',{name:'Route comparison'})).toBeVisible();
  state.finish = true;
  const card = page.getByRole('article');
  await expect(card.getByRole('heading',{name:opening.title})).toBeVisible();
  await expect(card).toContainText('1 of 3');
  await expect(card).toContainText('1 of 2');
  await expect(card.getByRole('link',{name:'Open the posting'})).toHaveAttribute('href',opening.url);
  await page.keyboard.press('y');
  await expect(card.getByRole('heading',{name:'Implementation Engineer'})).toBeVisible();
  await expect(card).toContainText('2 of 2');
  await page.keyboard.press('s');
  await expect(page.getByRole('heading',{name:'All caught up.'})).toBeVisible();
  expect(state.labels).toEqual(['1:yes','2:no']);
  await page.reload();
  await expect(page.getByRole('heading',{name:'No jobs to review.'})).toBeVisible();
  await page.getByRole('button',{name:'New search'}).click();
  await expect(page.getByRole('button',{name:'Find jobs'})).toBeVisible();
});

test('live-off state explains how to enable the disabled search', async ({page}) => {
  const state = await mockFinder(page,false);
  await page.goto('/finder');
  await expect(page.getByRole('alert')).toHaveText('Live runs are off. Set CAREER_ALLOW_LIVE=1 in backend/.env and restart.');
  await expect(page.getByRole('button',{name:'Find jobs'})).toBeDisabled();
  expect(state.started).toBe(false);
});

import { expect, test, type Page } from '@playwright/test';
import { criteria, opening, profile } from '../fixtures/finder';
import { zero } from '../../app/finder/progress';
import type { FinderCriteria, FinderEvent, FinderJob, FinderRun } from '../../app/types';

async function mockFinder(page: Page, live: boolean, loaded = true) {
  const state = { started: false, finish: false, labels: [] as string[], criteria: null as FinderCriteria | null };
  const run: FinderRun = { id: 'search', status: 'running', target_count: 2, message: 'Searching', routes: criteria.enabled_routes };
  const rows: FinderJob[] = [opening, { ...opening, id: 2, title: 'Implementation Engineer' }];
  const counts = { ...zero(), good_saved: 1, jobs_found: 3, unique: 2, passed_filter: 2 };
  const events: FinderEvent[] = [
    { id: 1, kind: 'rewrite', titles: ['Engineer'] },
    { id: 2, kind: 'save', route: opening.route, title_variant: 'Engineer', company: opening.company,
      job_title: opening.title, progress: counts },
    { id: 3, kind: 'rank_started' }, { id: 4, kind: 'summary', overall: counts, routes: { [opening.route]: counts } },
  ];
  let currentProfile = loaded ? profile : { ...profile, resume_name: null, imported_at: null, facts: [], counts: {} };
  await page.route('**/api/profile/import/resume', route => {
    expect(route.request().headers()['content-type']).toContain('multipart/form-data');
    const body = route.request().postDataBuffer()?.toString() || '';
    expect(body).toContain('Synthetic resume with SQL skills.');
    const filename = body.match(/name="file"; filename="([^"]+)"/)?.[1];
    expect(filename).toBeTruthy();
    currentProfile = { ...profile, resume_name: filename! };
    return route.fulfill({json: {id:'resume'}});
  });
  await page.route('**/api/finder/**', async route => {
    const req = route.request();
    const { pathname, searchParams } = new URL(req.url());
    expect(searchParams.has('dry_run')).toBe(false);
    if (pathname.endsWith('/profile')) return route.fulfill({json: currentProfile});
    if (pathname.endsWith('/status')) return route.fulfill({ json: { live_enabled: live, ready: live && !!currentProfile.facts.length, run_cap_usd: .75, message: '' } });
    if (pathname.endsWith('/criteria')) return route.fulfill({ json: loaded ? criteria : { ...criteria, target_roles: [], locations: [], remote_ok: false } });
    if (pathname.endsWith('/latest')) return route.fulfill({ contentType: 'application/json', body: JSON.stringify(state.started ? run : null) });
    if (pathname.endsWith('/runs')) {
      state.criteria = req.postDataJSON().criteria;
      state.started = true;
      return route.fulfill({ status: 202, json: { ...run, status: 'queued' } });
    }
    if (pathname.endsWith('/events')) {
      if (state.finish) {
        run.status = 'completed';
        run.outcome = { scanned: 5, judged: 2, saved: 2, cost_usd: .03, feeds: 3, failed_feeds: 0, top_reasons: [] };
      }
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
  expect(state.criteria).toEqual({ ...criteria, target_count: 2 });
  await expect(page.getByText('Greenhouse · 1',{exact:true})).toBeVisible();
  await expect(page.getByRole('status')).toContainText('saved Sample Co, Forward Deployed Engineer');
  await expect(page.getByRole('table')).toHaveCount(0);
  await page.getByText('Details',{exact:true}).click();
  await expect(page.getByRole('table',{name:'Route comparison'})).toBeVisible();
  state.finish = true;
  const card = page.getByRole('article');
  await expect(card.getByRole('heading',{name:opening.title})).toBeVisible();
  await expect(card).toContainText('Scanned 5 jobs · 2 judged · 2 saved · $0.03');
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
  await expect(card).toContainText('Scanned 5 jobs · 2 judged · 2 saved · $0.03');
  await page.getByRole('button',{name:'New search'}).click();
  await expect(page.getByRole('button',{name:'Find jobs'})).toBeVisible();
});

test('live-off state explains how to enable the disabled search', async ({page}) => {
  const state = await mockFinder(page,false);
  await page.goto('/finder');
  await expect(page.locator('p[role="alert"]')).toHaveText('Live runs are off. Set CAREER_ALLOW_LIVE=1 in backend/.env and restart.');
  await expect(page.getByRole('button',{name:'Find jobs'})).toBeDisabled();
  await expect(page.getByLabel('Resume file')).toBeDisabled();
  expect(state.started).toBe(false);
});

test('criteria textareas expand while editing and scroll only above six lines', async ({page}) => {
  await mockFinder(page, true);
  await page.goto('/finder');
  const field = page.getByLabel('Target roles');
  const height = () => field.evaluate(el => el.getBoundingClientRect().height);
  const minHeight = await height();
  await field.fill('Engineer\nAnalyst\nDesigner\nManager');
  expect(await height()).toBeGreaterThan(minHeight);
  expect(await field.evaluate(el => el.scrollHeight <= el.clientHeight + 1)).toBe(true);
  await field.fill(Array(6).fill('Engineer').join('\n'));
  const maxHeight = await height();
  await field.fill(Array(9).fill('Engineer').join('\n'));
  expect(await height()).toEqual(maxHeight);
  expect(await field.evaluate(el => el.scrollHeight > el.clientHeight)).toBe(true);
  await field.fill('Analyst');
  expect(await height()).toEqual(minHeight);
});

for (const mode of ['file', 'paste']) {
  test('resume ' + mode + ' unlocks criteria once role and location are set', async ({page}) => {
    const state = await mockFinder(page, true, false);
    await page.goto('/finder');
    const find = page.getByRole('button', {name: 'Find jobs'});
    await expect(find).toBeDisabled();
    await expect(page.getByText('Upload your resume first. The fit judge needs it.')).toBeVisible();
    if (mode === 'file') await page.getByLabel('Resume file').setInputFiles({name:'resume.txt', mimeType:'text/plain', buffer:Buffer.from('Synthetic resume with SQL skills.')});
    else {
      await page.getByLabel('Paste text').check();
      await page.getByLabel('Resume text').fill('Synthetic resume with SQL skills.');
    }
    await page.getByRole('button', {name:'Import resume'}).click();
    await expect(page.getByText(mode === 'file' ? 'resume.txt' : 'pasted-resume.txt', {exact:true})).toBeVisible();
    await page.getByText('Facts used by the fit judge (1)').click();
    await expect(page.locator('.finder-profile li')).toContainText('SQL');
    await expect(page.getByText('Add at least one target role and a location or remote.')).toBeVisible();
    await page.getByLabel('Target roles', {exact:true}).fill('Engineer');
    await expect(find).toBeDisabled();
    await page.getByLabel('Include remote jobs').check();
    await page.getByLabel('Salary minimum', {exact:true}).fill('90000');
    await page.getByLabel('Excluded title terms', {exact:true}).fill('director');
    await page.getByLabel('Candidate notes').fill('Early career');
    await page.getByLabel('Target jobs', {exact:true}).fill('');
    await expect(find).toBeDisabled();
    await page.getByLabel('Target jobs', {exact:true}).fill('4');
    await page.getByLabel('Ashby', {exact:true}).uncheck();
    await expect(find).toBeEnabled();
    await find.click();
    await expect(page.getByRole('heading', {name:'Finding jobs'})).toBeVisible();
    expect(state.criteria).toMatchObject({target_roles: ['Engineer'], locations: [], remote_ok: true,
      salary_min: 90000, excluded_title_terms: ['director'], candidate_notes: 'Early career', target_count: 4,
      enabled_routes: ['greenhouse_site_search']});
  });
}

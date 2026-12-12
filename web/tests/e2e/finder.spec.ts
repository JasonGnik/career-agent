import { expect, test, type Page } from '@playwright/test';
import { criteria, opening, profile, options } from '../fixtures/finder';
import { zero } from '../../app/finder/progress';
import type { FinderCriteria, FinderEvent, FinderJob, FinderRun } from '../../app/types';

async function mockFinder(page: Page, live: boolean, loaded = true, tavilyAvailable = true) {
  const rows: FinderJob[] = [opening, { ...opening, id: 2, title: 'Implementation Engineer' }];
  const state = { rows, started: false, finish: false, showSkip: false, labels: [] as string[], criteria: null as FinderCriteria | null };
  const run: FinderRun = { id: 'search', status: 'running', target_count: 2, message: 'Searching', routes: criteria.routes };
  const counts = { ...zero(), good_saved: 1, jobs_found: 3, unique: 2, passed_filter: 2 };
  const events: FinderEvent[] = [
    { id: 1, kind: 'rewrite', titles: ['Engineer'] },
    { id: 2, kind: 'save', route: opening.route, title_variant: 'Engineer', company: opening.company,
      job_title: opening.title, progress: counts },
    { id: 3, kind: 'dedupe_skip', route: opening.route, title_variant: 'Engineer', company: opening.company,
      job_title: opening.title, reason: 'already considered in this run', progress: counts },
    { id: 4, kind: 'rank_started' }, { id: 5, kind: 'summary', overall: counts, routes: { [opening.route]: counts } },
  ];
  let currentProfile = loaded ? profile : { ...profile, resume_name: null, imported_at: null, facts: [], counts: {} };
  let storedCriteria = loaded ? criteria : {...criteria, role_categories: [], cities: []};
  function visibleCriteria(body: FinderCriteria) {
    for (const key of ['per_branch_search_budget', 'backlog_cap', 'recency_bonus', 'tavily_credit_usd', 'preferences', 'note'])
      expect(body).not.toHaveProperty(key);
    return body;
  }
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
    if (pathname.endsWith('/status')) {
      const needsTavily = !tavilyAvailable && storedCriteria.routes.some(r => ['greenhouse_site_search', 'ashby_site_search'].includes(r));
      return route.fulfill({ json: { live_enabled: live, ready: live && !!currentProfile.facts.length && !needsTavily,
        run_cap_usd: .75, message: needsTavily ? 'Greenhouse and Ashby discovery require a Tavily API key' : '' } });
    }
    if (pathname.endsWith('/options')) return route.fulfill({json: options});
    if (pathname.endsWith('/criteria')) {
      if (req.method() === 'PUT') storedCriteria = visibleCriteria(req.postDataJSON());
      return route.fulfill({json: storedCriteria});
    }
    if (pathname.endsWith('/latest')) return route.fulfill({ contentType: 'application/json', body: JSON.stringify(state.started ? run : null) });
    if (pathname.endsWith('/runs')) {
      state.criteria = visibleCriteria(req.postDataJSON().criteria);
      state.started = true;
      return route.fulfill({ status: 202, json: { ...run, status: 'queued' } });
    }
    if (pathname.endsWith('/events')) {
      if (state.finish) {
        run.status = 'completed';
        run.outcome = { scanned: 5, title_matched: 3, reason_counts: {'title outside selected roles': 2}, judged: 2, saved: 2, cost_usd: .03, feeds: 3, failed_feeds: 0, top_reasons: ['title outside selected roles'] };
      }
      return route.fulfill({ json: { run, events: events.filter(e => e.id > Number(searchParams.get('after'))
        && (state.finish || e.id <= (state.showSkip ? 3 : 2))), has_more: false } });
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

test('application search opens editable criteria and goes straight to the review deck', async ({page}) => {
  const state = await mockFinder(page, true);
  state.started = state.finish = true;
  await page.goto('/finder?view=applications');
  await expect(page.getByRole('heading', {name:'Review your applications'})).toBeVisible();
  await page.getByRole('button', {name:'New search'}).click();
  await page.locator('summary').filter({hasText: 'Search settings'}).click();
  const count = page.getByRole('slider', {name:'Number of jobs'});
  await count.press('Home');
  await count.press('ArrowRight');
  const saved = page.waitForResponse(response =>
    response.url().endsWith('/api/finder/criteria') && response.request().method() === 'PUT');
  await page.getByRole('button', {name:'Save criteria'}).click();
  expect((await saved).ok()).toBe(true);
  state.started = state.finish = false;
  await page.reload();
  await page.locator('summary').filter({hasText: 'Search settings'}).click();
  await expect(count).toHaveValue('6');
  await page.getByRole('button', {name:'Find new jobs'}).click();
  expect(state.criteria?.target_count).toBe(6);
  state.finish = true;
  await expect(page.getByRole('link', {name:'Open application review'})).toHaveAttribute('href', '/apply');
  expect(state.labels).toEqual([]);
});

test('Find jobs shows progress and reviews one posting at a time with Y and S', async ({page}) => {
  const state = await mockFinder(page,true);
  await page.goto('/finder');
  await expect(page.getByText('Spend cap $0.75 per run')).toBeVisible();
  await page.locator('summary').filter({hasText: 'Search settings'}).click();
  await page.getByRole('slider', {name: 'Number of jobs'}).press('Home');
  await page.getByRole('button',{name:'Find jobs'}).click();
  await expect(page.getByRole('heading',{name:'Finding jobs'})).toBeVisible();
  expect(state.criteria).toEqual({ ...criteria, target_count: 5 });
  await expect(page.getByText('Freehire · 1',{exact:true})).toBeVisible();
  await expect(page.getByRole('status')).toContainText('saved Sample Co, Forward Deployed Engineer');
  const branches = page.getByRole('list', {name: 'Recent search branches'});
  await expect(branches).toContainText('Freehire · Engineer');
  await expect(branches).toContainText('saved +1');
  state.showSkip = true;
  await expect(page.getByRole('status')).toContainText('already considered in this run');
  await expect(page.getByRole('status')).not.toContainText('duplicate');
  await expect(page.getByRole('table')).toHaveCount(0);
  await page.getByText('Details',{exact:true}).click();
  await expect(page.getByRole('table',{name:'Route comparison'})).toBeVisible();
  state.finish = true;
  const card = page.getByRole('article');
  await expect(card.getByRole('heading',{name:opening.title})).toBeVisible();
  await expect(card).toContainText('Scanned 5 jobs · 3 title-matched · 2 judged · 2 saved · $0.03');
  await expect(card).toContainText('Overall 82/100');
  const assessment = card.getByRole('region', {name: 'Model assessment'});
  for (const text of ['Strong Fit', 'Technical skills90', 'Experience70', 'Behavioral / culture90', 'Career alignment80',
    ...opening.strengths, ...opening.gaps]) await expect(assessment).toContainText(text);
  await expect(card).toContainText('Eligibility unverified');
  await expect(card).toContainText('1 of 3');
  await expect(card).toContainText('1 of 2');
  await expect(card.getByRole('link',{name:'Open the posting'})).toHaveAttribute('href',opening.url);
  await page.keyboard.press('y');
  await expect(card.getByRole('heading',{name:'Implementation Engineer'})).toBeVisible();
  await expect(card).toContainText('2 of 2');
  await page.keyboard.press('s');
  await page.getByRole('button', {name:'Too senior'}).click();
  const skip = page.waitForRequest(request => request.url().endsWith('/finder/jobs/2/feedback'));
  await page.getByRole('button', {name:'Confirm skip'}).click();
  expect((await skip).postDataJSON()).toEqual({feedback:'no', note:'Too senior'});
  await expect(page.getByRole('heading',{name:'All caught up.'})).toBeVisible();
  expect(state.labels).toEqual(['1:yes','2:no']);
  await page.reload();
  await expect(page.getByRole('heading',{name:'No jobs to review.'})).toBeVisible();
  await expect(card).toContainText('Scanned 5 jobs · 3 title-matched · 2 judged · 2 saved · $0.03');
  await page.getByRole('button',{name:'New search'}).click();
  await expect(page.getByRole('button',{name:'Find jobs'})).toBeVisible();
});

test('No immediately advances to the newly ranked jobs and explains changes to fit', async ({page}) => {
  const state = await mockFinder(page, true);
  state.finish = true;
  state.rows.push({...opening, id: 3, title: 'Data Analyst'});
  await page.goto('/finder');
  const card = page.getByRole('article');
  await expect(card).toContainText('1 of 3');
  state.rows[1] = {...state.rows[1], rank_score: 80, rank_reason: '−2 points for similar roles you skipped'};
  state.rows.reverse();
  await card.getByRole('button', {name: 'No', exact: true}).click();
  await expect(card.getByRole('heading', {name: 'Data Analyst'})).toBeVisible();
  await expect(card).toContainText('2 of 3');
  await page.keyboard.press('n');
  await expect(card.getByRole('heading', {name: 'Implementation Engineer'})).toBeVisible();
  await expect(card).toContainText('Overall 82/100');
  await expect(card).toContainText('Rank score 80/100 · −2 points for similar roles you skipped');
  await expect(card).toContainText('3 of 3');
  expect(state.labels).toEqual(['1:no','3:no']);
});

test('a failed ranking refresh does not prompt for the same decision twice', async ({page}) => {
  const state = await mockFinder(page, true);
  state.finish = true;
  await page.goto('/finder');
  await expect(page.getByRole('heading', {name: opening.title})).toBeVisible();
  await page.route('**/api/finder/backlog', route => route.fulfill({status: 503}));
  await page.keyboard.press('n');
  await expect(page.getByRole('main').getByRole('alert')).toContainText('Decision saved. Could not refresh rankings.');
  await expect(page.getByRole('heading', {name: 'Implementation Engineer'})).toBeVisible();
  expect(state.labels).toEqual(['1:no']);
});

test('live-off state explains how to enable the disabled search', async ({page}) => {
  const state = await mockFinder(page,false);
  await page.goto('/finder');
  await expect(page.locator('p[role="alert"]')).toHaveText('Live runs are off. Enable live mode in Settings.');
  await expect(page.getByRole('alert').getByRole('link', {name: 'Settings'})).toHaveAttribute('href', '/settings');
  await expect(page.getByRole('button',{name:'Find jobs'})).toBeDisabled();
  await page.locator('summary').filter({hasText: 'Résumé and profile'}).click();
  await expect(page.getByLabel('Resume file')).toBeDisabled();
  expect(state.started).toBe(false);
});

test('switching to Freehire alone unlocks Find jobs without Tavily', async ({page}) => {
  const state = await mockFinder(page, true, true, false);
  await page.goto('/finder');
  const find = page.getByRole('button', {name: 'Find jobs'});
  await expect(find).toBeEnabled();
  await page.locator('summary').filter({hasText: 'Search settings'}).click();
  for (const name of ['Greenhouse', 'Ashby', 'LinkedIn guest'])
    await expect(page.getByRole('button', {name, exact: true})).toHaveAttribute('aria-pressed', 'false');
  await page.getByRole('button', {name: 'Greenhouse', exact: true}).click();
  await expect(find).toBeDisabled();
  await page.getByRole('button', {name: 'Greenhouse', exact: true}).click();
  await expect(find).toBeEnabled();
  await page.getByRole('slider', {name: 'Number of jobs'}).press('End');
  const startup = page.getByRole('button', {name: 'Prefer startups'});
  await expect(startup).toHaveAttribute('aria-pressed', 'false');
  await startup.click();
  for (const city of ['New York, NY', 'San Francisco Bay Area', 'Austin, TX']) {
    await page.getByRole('button', {name: '+ Add city'}).click();
    await page.getByRole('option', {name: city, exact: true}).click();
    await expect(page.getByRole('button', {name: 'Remove ' + city})).toBeVisible();
  }
  await find.click();
  await expect(page.getByRole('heading', {name: 'Finding jobs'})).toBeVisible();
  expect(state.criteria).toMatchObject({routes: ['freehire_search'], target_count: 100, prefer_startups: true,
    cities: options.cities, remote_regions: ['US']});
});

test('custom roles and suggested cities use the keyboard listbox and persist with structured filters', async ({page}) => {
  const state = await mockFinder(page, true);
  await page.goto('/finder');
  for (const text of ['Preferences', 'Advanced', 'Anything else?'])
    await expect(page.getByText(text, {exact: true})).toHaveCount(0);
  const preset = page.getByRole('button', {name: 'Forward Deployed Engineer', exact: true});
  await page.getByRole('button', {name: 'Remove Forward Deployed Engineer'}).click();
  await expect(preset).toHaveCount(0);
  await page.getByRole('button', {name: 'Remove Chicago, IL'}).click();
  await page.getByRole('button', {name: '+ Add role'}).click();
  const role = page.getByRole('combobox', {name: 'Search or add a role'});
  await role.fill('Field Enablement Lead');
  await expect(page.getByRole('option', {name: 'Add “Field Enablement Lead”'})).toBeVisible();
  await role.press('ArrowDown');
  await role.press('Enter');
  const custom = page.getByRole('button', {name: 'Field Enablement Lead', exact: true});
  await expect(custom).toHaveAttribute('aria-pressed','true');
  await page.reload();
  await expect(custom).toHaveAttribute('aria-pressed', 'true');
  await expect(preset).toHaveCount(0);
  await expect(page.getByRole('button', {name:'Remove Chicago, IL'})).toHaveCount(0);
  await page.locator('summary').filter({hasText: 'Search settings'}).click();
  const guest = page.getByRole('button', {name: 'LinkedIn guest', exact: true});
  await expect(guest).toHaveAttribute('aria-pressed', 'false');
  await expect(page.getByRole('button', {name: 'Freehire', exact: true})).toHaveAttribute('aria-pressed', 'true');
  await guest.click();
  await page.getByRole('button', {name:'Remote', exact:true}).click();
  await expect(page.getByRole('button',{name:'Find jobs'})).toBeDisabled();
  await page.getByRole('button', {name:'+ Add city'}).click();
  const city = page.getByRole('combobox', {name:'Search or add a city'});
  await city.fill('New York');
  await city.press('ArrowDown');
  await city.press('Enter');
  await page.getByRole('button', {name:'Entry', exact:true}).click();
  await page.getByRole('button', {name:'Associate', exact:true}).click();
  await page.getByRole('combobox', {name:'Posted within'}).selectOption({label:'Past week'});
  await page.getByRole('button', {name: 'Custom', exact: true}).click();
  const salary = page.getByRole('slider', {name:'Minimum base salary'});
  await salary.press('Home');
  await salary.press('ArrowRight');
  await expect(salary).toHaveAttribute('aria-valuetext', '$1k+');
  await page.getByRole('button',{name:'Find jobs'}).click();
  await expect(page.getByRole('heading',{name:'Finding jobs'})).toBeVisible();
  expect(state.criteria).toMatchObject({role_categories: [], role_list: ['Data Analyst', 'Field Enablement Lead'],
    custom_roles: ['Field Enablement Lead'], cities: ['New York, NY'],
    routes: [...criteria.routes, 'linkedin_guest_search'], salary_min: 1000, experience_levels: ['Entry','Associate'], posted_within_days: 7});
});

test('reset restores the unselected presets without starting a search', async ({page}) => {
  const state = await mockFinder(page, true);
  await page.goto('/finder');
  await page.getByRole('button', {name: 'Remove Data Analyst'}).click();
  await page.getByRole('button', {name: 'Reset roles'}).click();
  const restored = page.getByRole('button', {name: 'Data Analyst', exact: true});
  await expect(restored).toHaveAttribute('aria-pressed', 'false');
  await page.reload();
  await expect(restored).toHaveAttribute('aria-pressed', 'false');
  await expect(page.getByRole('button', {name: 'Find jobs'})).toBeDisabled();
  expect(state.started).toBe(false);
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
    await page.getByRole('button',{name:'Data Analyst',exact:true}).click();
    await expect(find).toBeEnabled();
    await expect(page.getByRole('button',{name:'Remote',exact:true})).toHaveAttribute('aria-pressed', 'true');
    await page.getByLabel('Remote region').selectOption({label:'US & Canada'});
    await page.locator('summary').filter({hasText: 'Search settings'}).click();
    await page.getByRole('button',{name:'Ashby',exact:true}).click();
    await expect(find).toBeEnabled();
    await find.click();
    await expect(page.getByRole('heading', {name:'Finding jobs'})).toBeVisible();
    expect(state.criteria).toMatchObject({role_categories: ['Data Analyst'], cities: [], workplace: ['On-site','Hybrid','Remote'],
      remote_regions: ['US','Canada'], routes: ['freehire_search', 'ashby_site_search']});
  });
}


test('pay, excluded titles and employer preferences persist without running a search', async ({page}) => {
  const state = await mockFinder(page, true);
  await page.goto('/finder?view=applications');
  await page.getByRole('button', {name: '$125k+'}).click();
  for (const [noun, value] of [['title term', 'Night shift'], ['company', 'Snowy Peaks'], ['preferred company', 'Paper Kite']]) {
    await page.getByRole('button', {name: '+ Add ' + noun, exact: true}).click();
    const input = page.getByRole('combobox', {name: 'Search or add a ' + noun});
    await input.fill(value);
    await input.press('Enter');
    await expect(page.getByRole('button', {name: 'Remove ' + value})).toBeVisible();
  }
  expect(state.started).toBe(false);
  await page.reload();
  await expect(page.getByRole('button', {name: '$125k+'})).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('group', {name: 'Exclusions'})).toContainText('Snowy Peaks');
  await expect(page.getByRole('group', {name: 'Companies'})).toContainText('Paper Kite');
  await page.getByRole('button', {name: 'Find new jobs'}).click();
  await expect(page.getByRole('heading', {name: 'Finding jobs'})).toBeVisible();
  expect(state.criteria).toMatchObject({salary_min: 125000, excluded_title_terms: ['Night shift'],
    excluded_companies: ['Snowy Peaks'], preferred_companies: ['Paper Kite']});
});

import { expect, test, type Page } from '@playwright/test';
import { criteria, opening, profile, options } from '../fixtures/finder';
import { zero } from '../../app/finder/progress';
import type { FinderCriteria, FinderEvent, FinderRun } from '../../app/types';

async function mockFinder(page: Page, live: boolean, loaded = true) {
  const state = { clearable: 0, backlogRequests: 0, started: false, finish: false, showSkip: false, feedbackRequests: 0, criteria: null as FinderCriteria | null };
  const run: FinderRun = { id: 'search', status: 'running', pool_count: 39, target_count: 40, message: 'Searching', routes: criteria.routes };
  const counts = { ...zero(), good_saved: 1, jobs_found: 3, unique: 2, passed_filter: 2 };
  const posting_level = {level: 'Associate', evidence: '2-3 years required', people_manager: false};
  const events: FinderEvent[] = [
    { id: 1, kind: 'rewrite', titles: ['Engineer'] },
    { id: 2, kind: 'save', route: opening.route, title_variant: 'Engineer', company: opening.company,
      job_title: opening.title, posting_level, progress: counts },
    { id: 3, kind: 'dedupe_skip', route: opening.route, title_variant: 'Engineer', company: opening.company,
      job_title: opening.title, reason: 'already considered in this run', progress: counts },
    { id: 4, kind: 'rank_started' }, { id: 5, kind: 'summary', overall: counts, routes: { [opening.route]: counts } },
  ];
  let currentProfile = loaded ? profile : { ...profile, resume_name: null, imported_at: null, facts: [], counts: {} };
  let storedCriteria = loaded ? criteria : {...criteria, role_categories: [], rule_profile: {...criteria.rule_profile, locations: {tiers: [['remote_us']]}}};
  function visibleCriteria(body: FinderCriteria) {
    for (const key of ['per_branch_search_budget', 'backlog_cap', 'recency_bonus', 'preferences', 'note'])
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
      return route.fulfill({ json: { live_enabled: live, ready: live && !!currentProfile.facts.length,
        run_cap_usd: .75, message: '' } });
    }
    if (pathname.endsWith('/options')) return route.fulfill({json: options});
    if (pathname.endsWith('/criteria')) {
      if (req.method() === 'PUT') storedCriteria = visibleCriteria(req.postDataJSON());
      return route.fulfill({json: storedCriteria});
    }

    if (pathname.endsWith('/runs')) {
      state.criteria = visibleCriteria(req.postDataJSON().criteria);
      state.started = true;
      run.status = 'running';
      run.pool_count = 39;
      delete run.outcome;
      return route.fulfill({ status: 202, json: { ...run, status: 'queued' } });
    }
    if (pathname.endsWith('/events') || pathname.endsWith('/latest')) {
      if (state.started && state.finish) {
        run.status = 'completed';
        run.pool_count = 40;
        run.preview = {company: opening.company, title: opening.title, posting_level};
        run.outcome = { scanned: 5, title_matched: 3, reason_counts: {'title outside selected roles': 2}, judged: 0, saved: 2, cost_usd: .03, feeds: 3, failed_feeds: 0, top_reasons: ['title outside selected roles'] };
      }
      if (pathname.endsWith('/latest')) return route.fulfill({ contentType: 'application/json', body: JSON.stringify(state.started ? run : null) });
      return route.fulfill({ json: { run, events: events.filter(e => e.id > Number(searchParams.get('after'))
        && (state.finish || e.id <= (state.showSkip ? 3 : 2))), has_more: false } });
    }
    if (pathname.endsWith('/backlog') && req.method() === 'DELETE') {
      expect(searchParams.get('confirmed_count')).toBe(String(state.clearable));
      const cleared = state.clearable;
      state.clearable = 0;
      state.started = false;
      return route.fulfill({json: {cleared}});
    }
    if (pathname.endsWith('/backlog')) {
      state.backlogRequests++;
      return route.fulfill({json: [opening]});
    }
    if (pathname.endsWith('/feedback')) state.feedbackRequests++;
    return route.abort();
  });
  await page.route('**/api/apply-deck', route => route.fulfill({json: {cards: [], counts: {}, clearable_count: state.clearable, unprepared: 0, submit_enabled: false, cost_usd: 0, weekly: {limit: 400, picked: 3}}}));
  return state;
}

test('application search stays editable after a run and links to the review deck', async ({page}) => {
  const state = await mockFinder(page, true);
  state.started = state.finish = true;
  await page.goto('/finder?view=applications');
  await expect(page.getByText('of 40 jobs found')).toContainText('40 of 40 jobs found');
  await expect(page.getByRole('heading', {name: 'Weekly target'})).toBeVisible();
  await expect(page.getByText('3 of 400 picked this week')).toBeVisible();
  await expect(page.getByText('400 reviews')).toBeVisible();
  await expect(page.getByText('Finder looks for 58 jobs per day.')).toBeVisible();
  await expect(page.getByRole('link', {name: 'Edit weekly target'})).toHaveAttribute('href', '/interview#target');
  await expect(page.getByText(/New search|Rename search|More search options|Search results details|Scanned 5 jobs|\$0.03/)).toHaveCount(0);
  await expect(page.getByRole('combobox', {name: 'Search run'})).toHaveCount(0);
  await page.getByRole('button', {name:'Change search filters'}).click();
  await expect(page.getByRole('heading', {name:'Search criteria'})).toBeVisible();
  await page.locator('summary').filter({hasText: 'Experience and travel'}).click();
  const years = page.getByLabel('Years of experience');
  await years.selectOption('4.5');
  const saved = page.waitForResponse(response =>
    response.url().endsWith('/api/finder/criteria') && response.request().method() === 'PUT');
  await page.getByRole('button', {name:'Save criteria'}).click();
  expect((await saved).ok()).toBe(true);
  state.started = state.finish = false;
  await page.reload();
  await page.getByRole('button', {name:'Change search filters'}).click();
  await page.locator('summary').filter({hasText: 'Experience and travel'}).click();
  await expect(years).toHaveValue('4.5');
  await page.getByRole('button', {name:'Back to plan'}).click();
  await page.getByRole('button', {name:'Find jobs', exact:true}).click();
  await expect(page.getByText('of 40 jobs found')).toContainText('39 of 40 jobs found');
  expect(state.criteria?.rule_profile.years?.experience).toBe(4.5);
  state.finish = true;
  await expect(page).toHaveURL(/\/apply$/);
});

test('search progress is compact and job decisions stay in Apply, including after reload', async ({page}) => {
  const state = await mockFinder(page,true);
  await page.goto('/finder');
  await page.getByRole('button', {name: 'Find jobs', exact: true}).click();
  await expect(page.getByText('39 of 40 jobs found')).toBeVisible();
  expect(state.criteria).toEqual(criteria);
  await expect(page.getByRole('button', {name:'Find jobs'})).toHaveCount(0);
  await expect(page.getByText('Freehire · 1',{exact:true})).toBeVisible();
  const branches = page.getByRole('table', {name: 'Recent search branches'});
  await expect(branches).toContainText('saved +1');
  await branches.getByRole('rowheader').hover();
  await expect(branches.getByRole('tooltip')).toContainText('Freehire · Engineer');
  await expect(page.getByRole('table', {name: 'Route comparison'})).toBeHidden();
  await expect(page.getByRole('status').filter({hasText: /Sample Co/})).toContainText('saved Sample Co, Forward Deployed Engineer');
  await expect(page.getByRole('status').filter({hasText: /Sample Co/})).toContainText('Associate · 2-3 years required');
  state.showSkip = true;
  const skipped = page.getByRole('status').filter({hasText: 'already considered in this run'});
  await expect(skipped).toBeVisible();
  await expect(skipped).not.toContainText(/duplicate|Sample Co/);
  await expect(page.getByRole('link', {name: 'Review jobs'})).toHaveAttribute('href', '/apply');
  await expect(page.getByRole('main').getByText(/Spent|reserved|Cost/)).toHaveCount(0);
  state.finish = true;
  await expect(page).toHaveURL(/\/apply$/);
  await page.goto('/finder');
  await expect(page.getByText('40 of 40 jobs found')).toBeVisible();
  await page.reload();
  await expect(page.getByText('40 of 40 jobs found')).toBeVisible();
  await expect(page.getByText(/Scanned 5 jobs|Estimated spend|\$0.03/)).toHaveCount(0);
  await expect(page.getByRole('button', {name:'Find new jobs'})).toBeEnabled();
  await expect(page.getByRole('button', {name: /^(Yes|No|Skip)$/})).toHaveCount(0);
  await expect(page.getByRole('heading', {name: opening.title})).toHaveCount(0);
  await expect(page.getByRole('region', {name: 'Employer posting'})).toHaveCount(0);
  await page.keyboard.press('y');
  await page.keyboard.press('n');
  expect(state.backlogRequests).toBe(0);
  expect(state.feedbackRequests).toBe(0);
});

test('existing search links still scope results, feedback, and the review link', async ({page}) => {
  const decisions: {search: string | null; path: string; feedback: string}[] = [];
  const fullTime = {...opening, id: 1, title: 'Platform QA Engineer', status: 'saved', feedback: 'yes'};
  const shared = {...opening, id: 2, title: 'Shared Quality Engineer', saved_in_other_searches: ['Full-time']};
  const partTime = {...opening, id: 3, title: 'Fractional Software Tester'};
  await page.route('**/api/finder/**', route => {
    const {pathname, searchParams} = new URL(route.request().url());
    const search = searchParams.get('search_id');
    if (pathname.endsWith('/backlog')) {
      return route.fulfill({json: search === 'full' ? [fullTime] : search === 'part' ?
        decisions.length ? [partTime] : [shared, partTime] : []});
    }
    if (pathname.endsWith('/feedback')) {
      const {feedback} = route.request().postDataJSON();
      decisions.push({search, path: pathname, feedback});
      return route.fulfill({json: {id: shared.id, status: 'skipped', feedback}});
    }
    return route.abort();
  });
  await page.goto('/finder?view=results&search_id=part');
  await expect(page.getByRole('heading', {name: shared.title})).toBeVisible();
  await expect(page.getByText('Saved in Full-time', {exact: true})).toBeVisible();
  await page.getByRole('button', {name: 'No', exact: true}).click();
  await expect(page.getByRole('heading', {name: partTime.title})).toBeVisible();
  await page.getByRole('button', {name:'Undo'}).click();
  await expect(page.getByRole('heading', {name:shared.title})).toBeVisible();
  expect(decisions).toEqual([]);
  await page.getByRole('button', {name:'No', exact:true}).click();
  await page.getByRole('button', {name:'Save now'}).click();
  await expect.poll(() => decisions).toEqual([{search: 'part', path: '/api/finder/jobs/2/feedback', feedback: 'no'}]);

  await page.goto('/finder?view=results&search_id=full');
  await expect(page.getByRole('region', {name: 'Saved jobs'})).toContainText(fullTime.title);
  await expect(page.getByRole('heading', {name:'1 saved job'})).toBeVisible();
  await expect(page.getByRole('link', {name: 'Open application review'})).toHaveAttribute('href', '/apply?search_id=full');
  await expect(page.getByRole('navigation', {name: 'Primary'}).getByRole('link', {name: 'Review'})).toHaveAttribute('href', '/apply?search_id=full');
  await page.goto('/finder?view=results&search_id=part');
  await expect(page.getByRole('heading', {name: partTime.title})).toBeVisible();
  await page.reload();
  await expect(page.getByRole('heading', {name: partTime.title})).toBeVisible();
});

async function editCriteria(page: Page) {
  await page.goto('/finder');
  await page.getByRole('button', {name: 'Change search filters'}).click();
}

test('server offline state explains disabled search', async ({page}) => {
  const state = await mockFinder(page,false);
  await editCriteria(page);
  await expect(page.locator('p[role="alert"]')).toHaveText('Live runs are disabled on this server.');
  await expect(page.getByRole('button',{name:'Find new jobs'})).toBeDisabled();
  await page.locator('summary').filter({hasText: 'Search settings'}).click();
  await page.locator('summary').filter({hasText: 'Résumé and profile'}).click();
  await expect(page.getByLabel('Resume file')).toBeDisabled();
  expect(state.started).toBe(false);
});

test('locations can tie, split and move across tiers without changing the workplace filters', async ({page}) => {
  const state = await mockFinder(page, true);
  await editCriteria(page);
  const location = page.getByRole('combobox', {name:'Search or add a city or remote'});
  await page.getByRole('button', {name:'Remove Chicago, IL'}).click();
  await page.getByRole('button', {name:'Remove Remote (US)'}).click();
  for (const value of ['NYC', 'SF', 'Remote']) {
    await location.fill(value);
    await location.press('Enter');
  }
  const first = page.getByRole('group', {name:'Tier 1', exact:true});
  for (const name of ['New York, NY', 'San Francisco Bay Area', 'Remote (US)'])
    await expect(first.getByRole('button', {name:'Remove ' + name})).toBeVisible();
  await page.getByLabel('Move Remote (US)', {exact:true}).selectOption({label:'New tier'});
  await page.getByLabel('Add location to').selectOption({label:'Tier 2'});
  await location.fill('Madison, WI');
  await page.getByRole('option', {name:'Add “Madison, WI”'}).click();
  await page.getByLabel('Move Remote (US)', {exact:true}).selectOption({label:'Tier 1'});
  await location.fill('madison, wi');
  await expect(page.getByText(/Already selected/)).toBeVisible();
  await location.press('Enter');
  await page.reload();
  await expect(page.locator('.plan-criteria')).toContainText('Madison, WI');
  await expect(page.locator('.plan-criteria')).not.toContainText('city:');
  await page.getByRole('button', {name:'Change search filters'}).click();
  await expect(page.getByRole('group', {name:'Tier 2', exact:true})).toContainText('Madison, WI');
  await page.getByRole('button', {name:'Find new jobs'}).click();
  await expect(page.getByText('39 of 40 jobs found')).toBeVisible();
  expect(state.criteria?.rule_profile.locations.tiers).toEqual([
    ['new_york_ny', 'san_francisco_bay_area', 'remote_us'], ['city:Madison, WI'],
  ]);
  expect(state.criteria?.rule_profile.work_modes).toEqual(criteria.rule_profile.work_modes);
});

test('search requires at least one source and uses the selected location order', async ({page}) => {
  const state = await mockFinder(page, true);
  await editCriteria(page);
  const find = page.getByRole('button', {name: 'Find new jobs'});
  await expect(find).toBeEnabled();
  await page.locator('summary').filter({hasText: 'Search settings'}).click();
  for (const name of ['Startup ATS boards', 'LinkedIn guest'])
    await expect(page.getByRole('button', {name, exact: true})).toHaveAttribute('aria-pressed', 'false');
  await page.getByRole('button', {name: 'Freehire', exact: true}).click();
  await expect(find).toBeDisabled();
  await page.getByRole('button', {name: 'Freehire', exact: true}).click();
  await expect(find).toBeEnabled();
  const location = page.getByRole('combobox', {name:'Search or add a city or remote'});
  await location.fill('NYC');
  await location.press('Enter');
  await page.getByLabel('Add location to').selectOption({label:'New tier'});
  await location.fill('Aus');
  await page.getByRole('option', {name:'Austin, TX'}).click();
  await page.getByRole('button', {name:'Move up tier 3'}).click();
  await find.click();
  await expect(page.getByText('39 of 40 jobs found')).toBeVisible();
  expect(state.criteria).toMatchObject({routes: ['freehire_search'], rule_profile: {
    locations: {tiers: [['chicago_il', 'new_york_ny'], ['austin_tx'], ['remote_us']]} }});
});

test('a PM choice survives reload alongside a saved preset and reaches the search', async ({page}) => {
  const state = await mockFinder(page, true);
  await editCriteria(page);
  await page.getByRole('button', {name: '+ Add role'}).click();
  const role = page.getByRole('combobox', {name: 'Search or add a role'});
  await role.fill('pm');
  await expect(page.getByRole('option', {name: 'Product Manager', exact: true})).toBeVisible();
  await page.getByRole('option', {name: 'Project Manager', exact: true}).click();
  await expect(page.getByRole('button', {name: 'Remove Project Manager'})).toBeVisible();
  await editCriteria(page);
  await page.getByRole('button', {name: 'Find new jobs'}).click();
  await expect(page.getByText('39 of 40 jobs found')).toBeVisible();
  expect(state.criteria).toMatchObject({
    role_categories: ['Forward Deployed Engineer'], custom_roles: ['Project Manager'], family_mode: 'auto',
  });
  expect(state.criteria?.role_list).toContain('Project Manager');
});

test('custom discovery terms and fixed location choices persist with workplace and posting rules', async ({page}) => {
  const state = await mockFinder(page, true);
  await editCriteria(page);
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
  const custom = page.getByRole('button', {name: 'Remove Field Enablement Lead'});
  await expect(custom).toBeVisible();
  await page.reload();
  await page.getByRole('button', {name: 'Change search filters'}).click();
  await expect(custom).toBeVisible();
  await expect(preset).toHaveCount(0);
  await expect(page.getByRole('button', {name:'Remove Chicago, IL'})).toHaveCount(0);
  await page.locator('summary').filter({hasText: 'Search settings'}).click();
  const guest = page.getByRole('button', {name: 'LinkedIn guest', exact: true});
  await expect(guest).toHaveAttribute('aria-pressed', 'false');
  await expect(page.getByRole('button', {name: 'Freehire', exact: true})).toHaveAttribute('aria-pressed', 'true');
  await guest.click();
  await page.getByRole('button', {name:'Remote', exact:true}).click();
  await expect(page.getByRole('button',{name:'Find new jobs'})).toBeDisabled();
  await expect(page.getByText(/Remote jobs are excluded/)).toBeVisible();
  await page.getByLabel('Add location to').selectOption({label:'New tier'});
  await page.getByLabel('Search or add a city or remote').fill('New York');
  await page.getByRole('group', {name:'Locations'}).getByRole('button', {name:'Add', exact:true}).click();
  await page.getByLabel('Posted within').selectOption('d7');
  await page.getByLabel('Minimum annual USD').selectOption('95000');
  await page.getByRole('button',{name:'Find new jobs'}).click();
  await expect(page.getByText('39 of 40 jobs found')).toBeVisible();
  expect(state.criteria).toMatchObject({role_categories: [], role_list: ['Data Analyst', 'Field Enablement Lead'],
    custom_roles: ['Field Enablement Lead'], routes: [...criteria.routes, 'linkedin_guest_search'],
    rule_profile: {pay: {minimum_annual_usd: 95000}, posting_age: 'd7', work_modes: ['on_site','hybrid'],
      locations: {tiers: [['remote_us'], ['new_york_ny']]}}});
});

test('only selected roles appear and their search titles are inspectable', async ({page}) => {
  const state = await mockFinder(page, true);
  await editCriteria(page);
  await expect(page.getByRole('button', {name: 'Remove Data Analyst'})).toHaveCount(0);
  await page.getByText('Titles Finder searches').click();
  await expect(page.getByText('Forward Deployed Engineer · Deployment Engineer')).toBeVisible();
  await page.getByRole('button', {name: 'Remove Forward Deployed Engineer'}).click();
  await page.reload();
  await page.getByRole('button', {name: 'Change search filters'}).click();
  await expect(page.getByRole('button', {name: 'Find new jobs'})).toBeDisabled();
  expect(state.started).toBe(false);
});

for (const mode of ['file', 'paste']) {
  test('resume ' + mode + ' unlocks criteria once role and location are set', async ({page}) => {
    const state = await mockFinder(page, true, false);
    await editCriteria(page);
    const find = page.getByRole('button', {name: 'Find new jobs'});
    await expect(find).toBeDisabled();
    await expect(page.getByText('Upload your resume first.')).toBeVisible();
    if (mode === 'file') await page.getByLabel('Resume file').setInputFiles({name:'resume.txt', mimeType:'text/plain', buffer:Buffer.from('Synthetic resume with SQL skills.')});
    else {
      await page.getByLabel('Paste text').check();
      await page.getByLabel('Resume text').fill('Synthetic resume with SQL skills.');
    }
    await page.getByRole('button', {name:'Import resume'}).click();
    await expect(page.getByText(mode === 'file' ? 'resume.txt' : 'pasted-resume.txt', {exact:true})).toBeVisible();
    await page.getByText('Profile facts (1)').click();
    await expect(page.locator('.finder-profile li')).toContainText('SQL');
    await expect(page.getByText('Add a target role to start searching.')).toBeVisible();
    await page.getByRole('button', {name: '+ Add role'}).click();
    await page.getByRole('option', {name: 'Data Analyst', exact: true}).click();
    await expect(find).toBeEnabled();
    await expect(page.getByRole('button',{name:'Remote',exact:true})).toHaveAttribute('aria-pressed', 'true');

    await page.locator('summary').filter({hasText: 'Search settings'}).click();
    await page.getByRole('button',{name:'Startup ATS boards',exact:true}).click();
    await expect(find).toBeEnabled();
    await find.click();
    await expect(page.getByText('39 of 40 jobs found')).toBeVisible();
    expect(state.criteria).toMatchObject({role_categories: ['Data Analyst'], rule_profile: {locations: {tiers:[['remote_us']]}},
      routes: ['freehire_search', 'ats_board_seed']});
  });
}

test('roles, experience and travel rules persist without a separate family editor', async ({page}) => {
  const state = await mockFinder(page, true);
  await editCriteria(page);
  await page.getByRole('button', {name: 'Remove Forward Deployed Engineer'}).click();
  await expect(page.getByText('Job families')).toHaveCount(0);
  await page.getByRole('button', {name: '+ Add role'}).click();
  await page.getByRole('option', {name: 'Data Analyst', exact: true}).click();
  await page.locator('summary').filter({hasText:'Experience and travel'}).click();
  await page.getByLabel('Years of experience').selectOption('0');
  await expect(page.getByLabel('Years above my experience')).toHaveValue('2');
  await page.getByLabel('Years above my experience').selectOption('1.5');
  await expect(page.getByText('Include jobs asking for up to 1.5 years of experience.')).toBeVisible();
  await page.getByLabel('Maximum travel').selectOption('t41_60');
  await expect(page.getByLabel('Rank lower above')).toHaveValue('t41_60');
  await page.getByLabel('Rank lower above').selectOption('t0_10');
  await page.getByRole('button', {name:'Entry level'}).click();
  expect(state.started).toBe(false);
  await page.reload();
  await page.getByRole('button', {name: 'Change search filters'}).click();
  await expect(page.getByRole('button', {name: 'Remove Data Analyst'})).toBeVisible();
  await page.getByRole('button', {name:'Find new jobs'}).click();
  await expect(page.getByText('39 of 40 jobs found')).toBeVisible();
  expect(state.criteria?.family_mode).toBe('auto');
  expect(state.criteria?.rule_profile).toMatchObject({
    levels: {keep: ['associate']},
    years: {experience:0, stretch:1.5, read_range_as:'low_end'},
    travel: {cut_above:'t41_60', rank_lower_above:'t0_10', read_range_as:'low_end'}
  });
});

test('qualifications, history, ranking and excluded companies persist independently', async ({page}) => {
  const state = await mockFinder(page, true);
  await editCriteria(page);
  await page.locator('summary').filter({hasText:'Employment and qualifications'}).click();
  await page.getByLabel('Active clearance').selectOption('secret');
  await page.getByRole('button', {name:'Willing to obtain clearance'}).click();
  await page.getByLabel('US work status').selectOption('work_visa_holder');
  await page.getByRole('button', {name:'I need sponsorship'}).click();
  await page.getByLabel('Highest degree').selectOption('associate');
  await page.getByRole('button', {name:'Temporary'}).click();
  await page.locator('summary').filter({hasText:'Ranking and history'}).click();
  await page.getByLabel('Add tie-breaker').selectOption('higher_pay');
  await page.getByRole('button', {name:'Move up Higher pay first'}).click();
  await expect(page.getByText(/Finder skips jobs you declined or applied to/)).toBeVisible();
  await expect(page.getByRole('button', {name:/Applied before|Already seen/})).toHaveCount(0);
  await page.getByRole('button', {name:'+ Add company'}).click();
  const input = page.getByRole('combobox', {name:'Search or add a company'});
  await input.fill('Paper Kite');
  await input.press('Enter');
  await expect(page.getByRole('button', {name:'Remove Paper Kite'})).toBeVisible();
  await page.reload();
  await page.getByRole('button', {name: 'Change search filters'}).click();
  await page.locator('summary').filter({hasText:'Ranking and history'}).click();
  await expect(page.getByRole('group', {name: 'Exclusions'})).toContainText('Paper Kite');
  await page.getByRole('button', {name:'Find new jobs'}).click();
  await expect(page.getByText('39 of 40 jobs found')).toBeVisible();
  expect(state.criteria?.rule_profile).toMatchObject({
    excluded_companies:['Paper Kite'], company_history_tags:['applied_before'], skip:['declined','applied'],
    employment_types:['full_time'], ranking:{order:['family_stance','higher_pay','location_tier']},
    work_authorization:{status:'work_visa_holder', needs_sponsorship:true}, clearance:{held:'secret', will_obtain:false},
    degree:{held:'associate', equivalent_experience_ok:true}
  });
});

test('clearing found jobs offers undo and resets the search plan', async ({page}) => {
  const state = await mockFinder(page, true);
  state.started = state.finish = true;
  state.clearable = 30;
  await page.goto('/finder');
  const clear = page.getByRole('button', {name: 'Clear found jobs'});
  await clear.click();
  await expect(page.getByText(/Clearing 30 found jobs/)).toBeVisible();
  await page.getByRole('button', {name:'Undo'}).click();
  expect(state.clearable).toBe(30);
  await clear.click();
  await page.getByRole('button', {name: 'Clear now'}).click();
  await expect(page.getByText('Cleared 30 jobs.', {exact:false})).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button', {name:'Find jobs', exact:true})).toBeEnabled();
  await expect(clear).toHaveCount(0);
  await expect(page.getByText(/jobs found/)).toHaveCount(0);
});

test('a missing role can be added directly from the plan', async ({page}) => {
  await mockFinder(page, true, false);
  await page.route('**/api/finder/profile', route => route.fulfill({json:profile}));
  await page.goto('/finder');
  await page.getByRole('button', {name:'+ Add role'}).click();
  const input = page.getByRole('combobox', {name:'Search or add a role'});
  await input.fill('Data Analyst');
  await input.press('Enter');
  await expect(page.locator('.plan-criteria')).toContainText('Data Analyst');
  await page.reload();
  await expect(page.locator('.plan-criteria')).toContainText('Data Analyst');
});

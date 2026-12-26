import { expect, test } from '@playwright/test';

test('costs separate subscription usage and pending charges from settled API spend', async ({page}) => {
  const api = {application: 'Studio · Designer', ats: 'Greenhouse', stage: 'Form fill', model: 'example-api',
    provider: 'anthropic', calls: 2, input_tokens: 1200, output_tokens: 300, billing: 'api', settled_usd: 0.00045, pending: 0};
  const cli = {...api, provider: 'codex', model: 'gpt-6-luna', calls: 3, billing: 'subscription', settled_usd: null,
    cached_input_tokens: 500, reasoning_output_tokens: 120, reasoning_effort: 'medium'};
  const rows = [api, cli, {...api, stage: 'Essays', provider: 'claude', model: 'sonnet', input_tokens: null,
    calls: 3, billing: 'subscription', settled_usd: null},
    {...api, stage: 'Search', application: null, ats: null, calls: 1, pending: 1, settled_usd: null}];
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/costs/budget', route => route.fulfill({json: {
    today: '2026-12-21', cap_usd: 2, settled_usd: .00045, held_usd: .16, paused: false,
  }}));
  await page.route('**/api/costs?*', route => {
    const query = new URL(route.request().url()).searchParams;
    const start = query.get('date') || '2026-12-21';
    const week = query.get('period') === 'week';
    return route.fulfill({json: {start, end: week ? '2026-12-27' : start, interviews: 0, submitted: week ? 2 : 1,
      rows: start !== '2026-12-21' ? [] : week ? [...rows, {...cli, application: 'Labs · Designer',
        calls: 1, cached_input_tokens: null, reasoning_output_tokens: null}] : rows}});
  });
  await page.goto('/');
  await page.getByRole('link', {name: 'Costs'}).click();
  await expect(page.getByText('6 on subscription')).toBeVisible();
  await expect(page.getByText('1 pending').first()).toBeVisible();
  await expect(page.getByText('9', {exact: true})).toBeVisible();
  await expect(page.getByText('$0.00045', {exact: true}).first()).toBeVisible();
  const essays = page.getByRole('row', {name: /Essays/});
  await expect(essays).toContainText('Subscription');
  await expect(essays).not.toContainText('$');
  const codex = page.getByRole('region', {name: 'Codex usage in this app'});
  await expect(codex).toContainText('3 calls');
  await expect(codex).toContainText('1,500 tokens');
  await expect(codex).toContainText('500 cached');
  await expect(codex).toContainText('120 reasoning');
  await expect(codex).toContainText('Plan share unavailable');
  await expect(codex).not.toContainText(/[%$]/);
  await page.getByRole('button', {name: 'Application'}).click();
  await page.getByRole('button', {name: /Studio/}).click();
  await expect(page.getByRole('row', {name: /Codex · gpt-6-luna · medium/})).toContainText('Subscription');
  await page.getByRole('button', {name: 'Codex only'}).click();
  const studio = page.getByRole('row', {name: /Studio/});
  await expect(studio).toContainText('500 cached');
  await expect(studio).toContainText('120 reasoning');
  await expect(studio).not.toContainText('$');
  await page.getByRole('button', {name: 'ATS'}).click();
  await expect(page.getByRole('button', {name: /Greenhouse/})).toBeVisible();
  await page.getByRole('button', {name: 'Week', exact: true}).click();
  await expect(page.getByText('$0.000225', {exact: true})).toBeVisible();
  await expect(codex).toContainText('4 calls');
  await expect(codex).toContainText('3,000 tokens');
  await expect(codex).toContainText('500+ cached');
  await expect(codex).toContainText('120+ reasoning');
  await page.setViewportSize({width: 375, height: 812});
  const table = page.getByRole('table', {name: 'Usage by ATS'});
  await expect(table).toContainText('Subscription');
  await expect(table).not.toContainText('$');
  await table.scrollIntoViewIfNeeded();
  await expect(table.getByText('Subscription')).toBeInViewport();
  await page.getByRole('button', {name: 'Previous week'}).click();
  await expect(page.getByText('No model activity in this period.')).toBeVisible();
});

test('dismissing the global alarm leaves the cap in force until removed', async ({page}) => {
  let cap: number | null = null;
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/costs/budget', route => {
    if (route.request().method() === 'PUT') cap = route.request().postDataJSON().cap_usd;
    return route.fulfill({json: {today: '2026-12-21', cap_usd: cap, settled_usd: 1, held_usd: 0,
      paused: cap !== null && cap <= 1}});
  });
  await page.goto('/costs');
  await page.getByLabel('Daily cap in USD').fill('1');
  await page.getByRole('button', {name: 'Save cap'}).click();
  await expect(page.getByText(/Daily cap reached/)).toBeVisible();
  await page.goto('/tracker');
  await page.getByRole('button', {name: 'Dismiss daily cap alert'}).click();
  await expect(page.getByText(/Daily cap reached/)).not.toBeVisible();
  expect(cap).toEqual(1);
  await page.getByRole('link', {name: 'Costs'}).click();
  await expect(page.getByLabel('Daily cap in USD')).toHaveValue('1');
  await page.getByRole('button', {name: 'Remove'}).click();
  await expect(page.getByText('Cap removed.')).toBeVisible();
  expect(cap).toBeNull();
});

test('all time includes zero settled spend and only today polls for usage', async ({page}) => {
  const queries: string[] = [];
  await page.clock.install();
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/costs?*', route => {
    const query = new URL(route.request().url()).searchParams;
    queries.push(query.get('period')!);
    const today = '2026-12-21';
    const start = query.get('date') || today;
    return route.fulfill({json:{today, start, end:start, submitted:3, interviews:1, rows:[]}});
  });
  await page.goto('/costs');
  await expect(page.getByRole('button', {name:'All time'})).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByText('$0.00', {exact:true})).toHaveCount(3);
  await expect(page.getByText('1 interview')).toBeVisible();
  const initial = queries.length;
  await page.clock.fastForward(16000);
  expect(queries.length).toBe(initial);
  expect(new Set(queries)).toEqual(new Set(['all']));
  await page.getByRole('button', {name:'Day', exact:true}).click();
  await expect(page.getByLabel('Report date')).toHaveValue('2026-12-21');
  const count = queries.length;
  await page.clock.fastForward(16000);
  await expect.poll(() => queries.length).toBe(count + 1);
  await page.getByRole('button', {name:'Previous day'}).click();
  await expect(page.getByText('3 submitted')).toBeVisible();
  await expect(page.getByLabel('Report date')).toHaveValue('2026-12-20');
  const historical = queries.length;
  await page.clock.fastForward(16000);
  expect(queries.length).toBe(historical);
});

test('a failed report and daily cap show a single recovery action', async ({page}) => {
  await page.route('**/api/**', route => route.fulfill({status:500, json:{detail:'Internal Server Error'}}));
  await page.goto('/costs');
  await expect(page.getByRole('main').getByRole('alert')).toHaveText(/Couldn’t load costs/);
  await expect(page.getByText(/Internal Server Error/)).toHaveCount(0);
  await page.route('**/api/costs?*', route => route.fulfill({json:{submitted:0, interviews:0, rows:[]}}));
  await page.getByRole('button', {name:'Try again'}).click();
  await expect(page.getByText('No model activity in this period.')).toBeVisible();
});

import { expect, test } from '@playwright/test';
import { mockWorkspace } from '../fixtures/workspace';

test('tracker filters its eight recorded applications from home', async ({ page }) => {
  const { writes } = await mockWorkspace(page);
  await page.goto('/');
  await page.getByRole('link', { name: 'Tracker', exact: true }).click();
  const table = page.getByRole('table', { name: 'Applications' });
  const rows = table.locator('tbody tr');
  await expect(rows).toHaveCount(8);
  for (const [button, count] of [['Applied', 3], ['Interview', 2], ['Offer', 1], ['Rejected', 2], ['All 8', 8]] as const) {
    await page.getByRole('button', { name: button, exact: true }).click();
    await expect(rows).toHaveCount(count);
    if (button === 'Offer') await expect(table.getByRole('rowheader')).toHaveText('Atlas Health');
  }
  expect(writes).toEqual([]);
});

test('home leads new users to quick setup and existing users to Finder', async ({ page }) => {
  let started = false;
  await page.route('**/api/profile/intake/status', route => route.fulfill({ json: { started } }));
  await page.goto('/');
  await expect(page.locator('.hero-actions .primary-button')).toHaveAttribute('href', '/finder?setup=1');
  started = true;
  await page.reload();
  await expect(page.locator('.hero-actions .primary-button')).toHaveAttribute('href', '/finder?view=applications');
});

test('tracker uses confirmed application history only and hides the chart below ten applications', async ({ page }) => {
  let deckRequested = false;
  await page.route('**/api/apply-deck**', route => {
    deckRequested = true;
    return route.abort();
  });
  await page.route('**/api/applications/history', route => route.fulfill({ json: {
    applications: ['ready', 'skipped', 'dry_run_filled', 'submission_unconfirmed', 'submitted', 'interview'].map(status => ({
      id: status, status, job: { company: status + ' Co', title: 'Engineer' },
      events: [{ status, origin: status === 'interview' ? 'gmail' : 'user_report', occurred_at: '2026-11-18T13:00:00Z' }],
    })),
    application_tracker: { cost_usd: 5 },
  } }));
  await page.goto('/tracker');
  const rows = page.getByRole('table', { name: 'Applications' }).locator('tbody tr');
  await expect(rows).toHaveCount(2);
  await expect(rows).toContainText(['interview CoEngineerNov 18Interview', 'submitted CoEngineerNov 18Applied']);
  await expect(rows).toContainText(['Gmail', 'Manual']);
  await expect(page.getByText(/pipeline|preparation spend|dry run|skipped/i)).toHaveCount(0);
  await page.getByRole('button', { name: 'Offer', exact: true }).click();
  await expect(page.getByRole('img', { name: /Application outcomes/ })).toHaveCount(0);
  await page.getByRole('button', { name: 'Clear filters' }).click();
  await expect(rows).toHaveCount(2);
  expect(deckRequested).toBe(false);
});

test('home returns to an unfinished profile review even with an older search plan', async ({page}) => {
  await page.route('**/api/profile/intake/status', route => route.fulfill({ json: { started: true, resume_step: 'review' } }));
  await page.goto('/');
  await expect(page.getByRole('link', {name: 'Review profile'})).toHaveAttribute('href', '/interview#review');
  await expect(page.getByRole('link', {name: 'Review jobs', exact:true})).toHaveAttribute('href', '/apply');
});

test('Tracker lets me edit and copy outreach without sending it', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  const { writes } = await mockWorkspace(page);
  await page.route('**/api/recruiters', route => {
    expect(route.request().method()).toBe('GET');
    return route.fulfill({ json: [{
      job_id: '42', company: 'Example Studio', job_title: 'Engineer', status: 'found', shared_background: [], calls: 1, cost_usd: 0,
      contacts: [{
        name: 'Taylor Fixture', title: 'Engineering Manager', kind: 'hiring_manager', confidence: 'possible',
        draft: 'Hi Taylor, I’m interested in the Engineer role at Example Studio. What would I tackle first?',
        linkedin_url: 'https://www.linkedin.com/in/fixture', evidence: ['Leads the engineering team.'],
      }],
    }] });
  });
  await page.goto('/tracker');
  await page.getByText('Example Studio · Engineer').click();
  await page.getByText('Why this person').click();
  await expect(page.getByText('Possible hiring manager match')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Copy work email' })).toHaveCount(0);
  await expect(page.getByText('Monid · 1 call · $0.00')).toBeVisible();
  await expect(page.getByRole('link', { name: 'Taylor Fixture on LinkedIn' }))
    .toHaveAttribute('href', 'https://www.linkedin.com/in/fixture');
  await page.getByText('Draft outreach').click();
  const draft = page.getByLabel('Draft for Taylor Fixture');
  await expect(draft).toHaveValue(/Hi Taylor,\s+.*Engineer role at Example Studio.*tackle first/);
  const edited = 'Hi Taylor, what would my first project be?';
  await draft.fill(edited);
  await page.getByRole('button', { name: 'Copy draft' }).click();
  await expect(page.getByText('Copied')).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(edited);
  await expect(page.getByRole('link', { name: /View in Review/ })).toHaveAttribute('href', '/apply?recruiter=42');
  expect(writes).toEqual([]);
});

test('Tracker switches one job at a time and keeps all contacts visible at the free daily limit', async ({ page }) => {
  const { writes } = await mockWorkspace(page);
  const changes: boolean[] = [];
  const lookup = {
    job_id: 'application:tracker-1', company: 'Northwind Labs', job_title: 'AI Engineer',
    enabled: false, status: 'waiting', message: 'Daily limit reached. Profile checks resume tomorrow.',
    calls: 4, cost_usd: 0, shared_background: [],
    contacts: Array.from({length: 10}, (_, i) => ({
      name: 'Contact ' + (i + 1), title: 'Recruiter', kind: 'recruiter', confidence: 'possible',
      linkedin_url: 'https://www.linkedin.com/in/fixture-' + i, evidence: [], confirmed: i < 3,
    })),
  };
  await page.route('**/api/recruiters', route => route.fulfill({json: changes.length ? [lookup] : []}));
  await page.route('**/api/recruiters/tracker-1', route => {
    expect(route.request().method()).toBe('POST');
    lookup.enabled = route.request().postDataJSON().enabled;
    changes.push(lookup.enabled);
    if (!lookup.enabled) {
      lookup.status = 'paused';
      lookup.message = 'Recruiter lookup is turned off.';
    }
    return route.fulfill({json: lookup});
  });
  await page.goto('/tracker');
  const row = page.getByRole('row', {name: /Northwind Labs/});
  await row.getByRole('button', {name: 'Find recruiter'}).press('Enter');
  const toggle = page.getByRole('dialog').getByRole('switch', {name: 'Find recruiter'});
  await expect(toggle).toBeEnabled();
  await toggle.press('Space');
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('switch')).toBeChecked();
  await expect(dialog.getByRole('status')).toContainText('Daily limit reached');
  await expect(dialog.getByText('Confirmed', {exact: true})).toHaveCount(3);
  await expect(dialog.getByText('Unconfirmed', {exact: true})).toHaveCount(7);
  await expect(dialog.getByRole('link')).toHaveCount(10);
  await page.reload();
  await page.getByRole('row', {name: /Maple Systems/}).getByRole('button', {name: 'Find recruiter'}).click();
  await expect(toggle).not.toBeChecked();
  await page.keyboard.press('Escape');
  await row.getByRole('button', {name: '10 contacts'}).click();
  await expect(toggle).toBeChecked();
  await expect(dialog.getByText('Contact 10')).toBeVisible();
  expect(changes).toEqual([true]);
  await dialog.getByRole('switch').click();
  await expect(dialog.getByRole('switch')).not.toBeChecked();
  await expect(dialog.getByRole('link')).toHaveCount(10);
  await page.reload();
  await row.getByRole('button', {name: '10 contacts'}).click();
  await expect(toggle).not.toBeChecked();
  expect(changes).toEqual([true, false]);
  expect(writes).toEqual([]);
});

test('A tenant result can be checked against a company link without trusting the name alone', async ({ page }) => {
  const { writes } = await mockWorkspace(page);
  const contact = {name: 'Alex Example', title: 'Recruiter', kind: 'recruiter', confidence: 'possible',
    linkedin_url: 'https://www.linkedin.com/in/alex-example', evidence: [], confirmed: false};
  const lookup = {
    job_id: 'application:tracker-1', company: 'Northwind Labs', job_title: 'AI Engineer',
    enabled: true, status: 'found', needs_proof: true, shared_background: [], contacts: [contact],
  };
  await page.route('**/api/recruiters', route => route.fulfill({json: [lookup]}));
  await page.route('**/api/recruiters/tracker-1', route => {
    expect(route.request().postDataJSON()).toEqual({enabled: true, company_url: 'northwind.example'});
    lookup.needs_proof = false;
    contact.confirmed = true;
    return route.fulfill({json: lookup});
  });
  await page.goto('/tracker');
  await page.getByRole('row', {name: /Northwind Labs/}).getByRole('button', {name: '1 contact'}).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByText('Unconfirmed', {exact: true})).toBeVisible();
  await expect(dialog.getByText('Draft outreach')).toHaveCount(0);
  await dialog.getByText(/Add a company link/).click();
  await dialog.getByLabel(/Employer website/).fill('northwind.example');
  await dialog.getByRole('button', {name: 'Check employer'}).click();
  await expect(dialog.getByText('Confirmed', {exact: true})).toBeVisible();
  await expect(dialog.getByText(/Add a company link/)).toHaveCount(0);
  expect(writes).toEqual([]);
});

test('Find recruiter checks one saved job without approving it or enabling automatic outreach', async ({page}) => {
  const { writes } = await mockWorkspace(page);
  const job = {company: 'Example Studio', title: 'Backend Engineer', location: 'Remote', url: 'https://jobs.lever.co/example/42'};
  const card = {finder_id: 42, version: 1, status: 'ready', reason: '', job,
    form: {fields: [{id: 'name', label: 'Name', type: 'text', required: true, options: []}]}, answers: {}};
  const lookup = {job_id: '42', enabled: true, company: job.company, job_title: job.title, status: 'needs_company',
    contacts: [], shared_background: [], message: 'We couldn’t confirm the company from this posting.'};
  await page.route('**/api/apply-deck', route => route.fulfill({json: {
    cards: [card], counts: {}, cost_usd: 0, unprepared: 0, submit_enabled: false,
  }}));
  const calls: string[] = [];
  await page.route('**/api/recruiters', route => route.fulfill({json: calls.length ? [lookup] : []}));
  await page.route('**/api/recruiters/finder-42', route => {
    expect(route.request().method()).toBe('POST');
    const { company_url, enabled } = route.request().postDataJSON();
    expect(enabled).toBe(true);
    calls.push(company_url);
    if (company_url) {
      lookup.status = 'no_match';
      lookup.message = 'We couldn’t verify that a recruiter currently works for this company.';
    }
    return route.fulfill({json: lookup});
  });
  await page.goto('/apply');
  await page.getByRole('button', {name: 'Find recruiter'}).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('switch')).not.toBeChecked();
  expect(calls).toEqual([]);
  await page.keyboard.press('Escape');
  await page.getByRole('article').getByRole('switch', {name: 'Find recruiter'}).click();
  await expect(dialog).toContainText('couldn’t confirm the company');
  await dialog.getByLabel(/Employer website/).fill('example.test');
  await dialog.getByRole('button', {name: 'Check employer'}).click();
  await expect(dialog).toContainText('couldn’t verify');
  await expect(dialog.getByRole('button', {name: 'Copy draft'})).toHaveCount(0);
  // When Tab leaves the last modal control, Chromium routes shortcuts through the document body.
  await dialog.getByRole('button', {name: 'Try again'}).focus();
  await page.keyboard.press('Tab');
  expect(await page.evaluate(() => document.activeElement === document.body)).toBe(true);
  await page.keyboard.press('y');
  await page.keyboard.press('a');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('button', {name: 'Application answers'})).toHaveAttribute('aria-pressed', 'false');
  await expect(page.getByRole('switch', {name: 'Find recruiter'})).toBeChecked();
  await expect(page.getByRole('article')).toContainText('Backend Engineer');
  expect(calls).toEqual(['', 'example.test']);
  expect(writes).toEqual([]);
});

test('Tracker starts recruiter lookup for the selected application and explains missing setup', async ({page}) => {
  const { writes } = await mockWorkspace(page);
  await page.route('**/api/recruiters', route => route.fulfill({json: []}));
  await page.route('**/api/recruiters/tracker-1', route => {
    expect(route.request().method()).toBe('POST');
    return route.fulfill({status: 409, json: {detail: 'Connect Monid in Settings to find a recruiter.'}});
  });
  await page.goto('/tracker');
  const row = page.getByRole('row', {name: /Northwind Labs/});
  await row.getByRole('button', {name: 'Find recruiter'}).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('Northwind Labs · AI Engineer');
  await dialog.getByRole('switch').click();
  await expect(dialog.getByRole('link', {name: 'Monid settings'})).toHaveAttribute('href', '/settings#monid');
  expect(writes).toEqual([]);
});

test('Gmail sync shows a new LinkedIn connection and preserves the draft without a submission', async ({ page }) => {
  let connected = false;
  await page.route('**/api/applications/history', route => route.fulfill({ json: {
    gmail_connected: true, applications: [],
  } }));
  await page.route('**/api/recruiters', route => route.fulfill({ json: [{
    job_id: '1', company: 'Example Studio', job_title: 'Designer', status: 'found', shared_background: [],
    contacts: [{ name: 'Alex Example', title: 'Recruiter', kind: 'recruiter', confidence: 'likely',
      linkedin_url: 'https://www.linkedin.com/in/alex-example', evidence: [], draft: 'Hello Alex',
      connected_at: connected ? '2026-12-22T02:00:00Z' : undefined }],
  }] }));
  await page.route('**/api/applications/sync-gmail', route => {
    connected = true;
    return route.fulfill({ json: { connected: 1, updated: 0, skipped: 0, unmatched: [], truncated: false } });
  });
  await page.goto('/tracker');
  const summary = page.locator('.tracked-recruiters > details > summary');
  await expect(summary).toContainText('1 contact');
  await summary.click();
  await page.getByText('Draft outreach').click();
  const draft = page.getByLabel('Draft for Alex Example');
  await draft.fill('Thanks for connecting!');
  await page.getByRole('button', { name: 'Sync Gmail' }).click();
  await expect(summary).toContainText('Connected Dec 21');
  await expect(page.getByText('Next, message them')).toBeVisible();
  await expect(draft).toHaveValue('Thanks for connecting!');
});

test('Today counts reviewable jobs and recovers from failed activity reads', async ({page}) => {
  await page.route('**/api/profile/intake/status', route => route.fulfill({json:{started:true}}));
  await page.route('**/api/applications/history', route => route.fulfill({json:{
    application_tracker:{current:{interview:2,offer:1},no_response:3}, followups:[{due:true},{due:false}],
  }}));
  let failed = true;
  await page.route('**/api/apply-deck', route => failed ? route.fulfill({status:500}) : route.fulfill({json:{
    cards:[{status:'awaiting_answer'}, {status:'unsupported'}], weekly:{picked:2,found:4},
  }}));
  await page.goto('/');
  await expect(page.getByRole('alert').filter({hasText:'saved work'})).toBeVisible();
  failed = false;
  await page.getByRole('button', {name:'Try again'}).click();
  await expect(page.getByRole('link', {name:/1 Job to review 1 needs your input/})).toBeVisible();
  await expect(page.getByRole('link', {name:/4 Matches this week/})).toBeVisible();
  await expect(page.getByRole('link', {name:/2 Interviews.*1 follow-up due/})).toBeVisible();
});

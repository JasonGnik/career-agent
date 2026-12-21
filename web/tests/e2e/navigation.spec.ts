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

test('home leads new users to the interview and existing users to Finder', async ({ page }) => {
  let started = false;
  await page.route('**/api/profile/intake/status', route => route.fulfill({ json: { started } }));
  await page.goto('/');
  await expect(page.locator('.hero-actions .primary-button')).toHaveAttribute('href', '/interview');
  started = true;
  await page.reload();
  await expect(page.locator('.hero-actions .primary-button')).toHaveAttribute('href', '/finder?view=applications');
});

test('tracker uses confirmed application history only and keeps the chart visible while filtering', async ({ page }) => {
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
  await expect(page.getByRole('img', { name: /Application outcomes/ })).toBeVisible();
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
  await expect(page.getByText('Possible hiring manager match')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Copy work email' })).toHaveCount(0);
  await expect(page.getByText('Monid · 1 call · $0.00')).toBeVisible();
  await expect(page.getByRole('link', { name: 'Taylor Fixture on LinkedIn' }))
    .toHaveAttribute('href', 'https://www.linkedin.com/in/fixture');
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

test('Review and Finder share opt-in outreach with a clear setup path and search limit', async ({ page }) => {
  await mockWorkspace(page);
  const prefs = {enabled: false, available: true, connected: false, shared_background: false,
    verify_work_email: false, search_limit: 30, searches_used: 0};
  const writes: boolean[] = [];
  await page.route('**/api/recruiters/preferences', route => {
    if (route.request().method() === 'PUT') {
      const changes = route.request().postDataJSON();
      expect(changes).toEqual({ enabled: true, shared_background: false, verify_work_email: false });
      prefs.enabled = changes.enabled;
      writes.push(changes.enabled);
    }
    return route.fulfill({json: prefs});
  });
  await page.goto('/apply');
  const toggle = page.getByRole('switch', {name: 'Recruiter outreach'});
  await expect(toggle).toBeDisabled();
  await toggle.focus();
  await expect(page.getByText(/MONID_API_KEY/)).toBeVisible();
  await toggle.press('Space');
  expect(writes).toEqual([]);
  prefs.connected = true;
  await page.goto('/finder');
  await toggle.click();
  await expect(toggle).toBeChecked();
  await page.goto('/apply');
  await expect(toggle).toBeChecked();
  prefs.searches_used = 30;
  await toggle.hover();
  await expect(page.getByText(/30 of 30 free Monid searches used today/)).toBeVisible();
  expect(writes).toEqual([true]);
});

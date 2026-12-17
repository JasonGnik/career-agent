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

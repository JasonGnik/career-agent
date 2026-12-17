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

test('search and status narrow the same history and can be cleared together', async ({ page }) => {
  const { writes } = await mockWorkspace(page);
  await page.goto('/tracker');
  const rows = page.getByRole('table', { name: 'Applications' }).locator('tbody tr');
  await page.getByRole('searchbox', { name: 'Search applications' }).fill(' HEALTH ');
  await expect(rows).toHaveCount(2);
  await page.getByRole('button', { name: 'Offer', exact: true }).click();
  await expect(rows).toContainText('Atlas Health');
  await page.getByRole('searchbox').fill('product engineer');
  await page.getByRole('button', { name: 'Clear filters' }).click();
  await expect(rows).toHaveCount(8);
  expect(writes).toEqual([]);
});

test('home returns to an unfinished profile review even with an older search plan', async ({page}) => {
  await page.route('**/api/profile/intake/status', route => route.fulfill({ json: { started: true, resume_step: 'review' } }));
  await page.goto('/');
  await expect(page.getByRole('link', {name: 'Review profile'})).toHaveAttribute('href', '/interview#review');
  await expect(page.getByRole('link', {name: 'Review jobs', exact:true})).toHaveAttribute('href', '/apply');
});

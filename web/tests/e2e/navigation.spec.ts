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

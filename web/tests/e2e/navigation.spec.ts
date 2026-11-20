import { expect, test } from '@playwright/test';
import { mockWorkspace } from '../fixtures/workspace';

test('landing opens the pending queue and tracker filters its eight recorded applications', async ({ page }) => {
  const { writes } = await mockWorkspace(page);
  await page.goto('/');
  await page.getByRole('link', { name: 'Review queue (3)' }).click();
  await expect(page.getByRole('button', { name: 'Approve', exact: true })).toBeEnabled();
  await page.getByRole('link', { name: 'Career Agent home' }).click();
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

test('empty workspace keeps the interview available and shows an empty queue without a receipt', async ({ page }) => {
  await mockWorkspace(page, { order: [] });
  await page.goto('/');
  await expect(page.getByRole('link', { name: 'Start the interview' })).toBeVisible();
  await expect(page.getByRole('link', { name: /Review queue/i })).toHaveCount(0);
  await page.goto('/review');
  await expect(page.getByRole('heading', { name: 'Queue clear.' })).toBeVisible();
  await expect(page.getByText('SENT', { exact: true })).toHaveCount(0);
  await page.goto('/done');
  await expect(page.getByRole('link', { name: 'Open the tracker' })).toBeVisible();
});

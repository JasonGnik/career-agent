import { mkdir } from 'node:fs/promises';
import path from 'node:path';
import { expect, test, type Page } from '@playwright/test';
import { mockWorkspace } from './fixtures/workspace';

async function capture(page: Page, name: string) {
  const directory = path.resolve('tests/screenshots');
  await mkdir(directory, { recursive: true });
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: path.join(directory, name + '.png'), fullPage: true, animations: 'disabled' });
}

test('landing and interview', async ({ page }) => {
  await mockWorkspace(page);
  await page.goto('/');
  await expect(page.getByRole('link', { name: 'Application review' })).toBeVisible();
  await capture(page, '01-landing');
  await page.getByRole('link', { name: 'Start the interview' }).click();
  await expect(page.getByRole('heading', { name: 'What roles are you going after?' })).toBeVisible();
  await capture(page, '02-interview');
});

test('tracker with eight application histories', async ({ page }) => {
  await mockWorkspace(page);
  await page.goto('/tracker');
  await expect(page.getByRole('table', { name: 'Applications' }).locator('tbody tr')).toHaveCount(8);
  await capture(page, '05-tracker');
});

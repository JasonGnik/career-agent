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

test('landing and optional interview prompts', async ({ page }) => {
  await mockWorkspace(page);
  await page.goto('/');
  await expect(page.getByRole('link', { name: 'Application review' })).toBeVisible();
  await capture(page, '01-landing');
  await page.getByRole('link', { name: 'Start the interview' }).click();
  await page.getByRole('link', { name: 'Interview topics' }).click();
  await page.getByRole('button', { name: /Optional/ }).click();
  await page.getByText(/what was the action/).click();
  const answer = page.getByRole('textbox', { name: 'Your answer' });
  await answer.fill('I led the rollout of a scheduling tool with clinic teams. I worked on-site to help staff use the new workflow.');
  await page.getByRole('button', { name: 'Send answer' }).click();
  await expect(page.getByText('Saved to your profile.')).toBeVisible();
  await expect(page.getByText(/what was the result/)).toBeVisible();
  await capture(page, '02-interview');
});

test('tracker with eight application histories', async ({ page }) => {
  await mockWorkspace(page);
  await page.goto('/tracker');
  await expect(page.getByRole('table', { name: 'Applications' }).locator('tbody tr')).toHaveCount(8);
  await capture(page, '05-tracker');
});

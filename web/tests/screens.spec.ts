import { mkdir } from 'node:fs/promises';
import path from 'node:path';
import { expect, test, type Page } from '@playwright/test';
import { mockWorkspace, type CardKind } from './fixtures/workspace';

function sampleStack(fourthCard: CardKind = 'clear'): CardKind[] {
  return Array.from({ length: 12 }, (_, i) => i === 3 ? fourthCard : 'clear');
}

async function capture(page: Page, name: string) {
  const directory = path.resolve('tests/screenshots');
  await mkdir(directory, { recursive: true });
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: path.join(directory, name + '.png'), fullPage: true, animations: 'disabled' });
}

test('landing and a conversation with Pip', async ({ page }) => {
  await mockWorkspace(page, { order: sampleStack() });
  await page.goto('/');
  await expect(page.getByRole('link', { name: /Review queue/ })).toBeVisible();
  await capture(page, '01-landing');
  await page.getByRole('link', { name: 'Start the interview' }).click();
  const answer = page.getByRole('textbox', { name: 'Your answer' });
  await answer.fill('I led the rollout of a scheduling tool with clinic teams. I worked on-site to help staff use the new workflow.');
  await answer.press('Enter');
  await expect(page.getByRole('log')).toContainText('what was the result?');
  await answer.blur();
  await capture(page, '02-interview');
});

for (const [kind, filename, expanded] of [
  ['clear', '03a-review-card', null],
  ['resume', '03b-resume-changes', 'Resume'],
  ['job', '03c-job-criteria', 'Job'],
] as const) {
  test(filename, async ({ page }) => {
    await mockWorkspace(page, { order: sampleStack(kind) });
    await page.goto('/review');
    for (let i = 1; i <= 3; i++) {
      await expect(page.getByRole('article')).toContainText(i + ' of 12');
      await page.keyboard.press('s');
    }
    await expect(page.getByRole('article')).toContainText('4 of 12');
    if (expanded) await expect(page.getByRole('region', { name: expanded, exact: true })).toBeVisible();
    else await expect(page.getByText('All clear, press A')).toBeVisible();
    await capture(page, filename);
  });
}

test('completed queue with a confirmed receipt', async ({ page }) => {
  await mockWorkspace(page, { order: sampleStack() });
  await page.goto('/review');
  for (let i = 1; i <= 12; i++) {
    await expect(page.getByRole('article')).toContainText(i + ' of 12');
    await page.keyboard.press('a');
  }
  await expect(page.getByRole('heading', { name: 'Queue clear.' })).toBeVisible();
  await capture(page, '04-done');
});

test('tracker with eight application histories', async ({ page }) => {
  await mockWorkspace(page);
  await page.goto('/tracker');
  await expect(page.getByRole('table', { name: 'Applications' }).locator('tbody tr')).toHaveCount(8);
  await capture(page, '05-tracker');
});

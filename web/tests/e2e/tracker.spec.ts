import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';
import { mockWorkspace } from '../fixtures/workspace';

test('Tracker pages, searches and groups records without counting unanswered jobs twice', async ({page}) => {
  await mockWorkspace(page);
  const applications = Array.from({length: 43}, (_, i) => ({
    id: String(i), status: 'submitted', job: {company: 'Studio ' + i, title: 'Engineer'},
    events: [{status: 'submitted', origin: 'browser_confirmation', occurred_at: new Date(2026, 0, i + 1).toISOString()}],
  }));
  await page.route('**/api/applications/history', route => route.fulfill({json: {
    applications, application_tracker: {no_response: 1, no_response_ids: ['0']},
  }}));
  await page.goto('/tracker');
  const rows = page.getByRole('table', {name:'Applications'}).getByRole('rowheader');
  await expect(rows).toHaveCount(20);
  await expect(rows.first()).toHaveText('Studio 42');
  await page.getByRole('button', {name: 'Next'}).click();
  await expect(rows.first()).toHaveText('Studio 22');
  await page.getByLabel('Sort applications').selectOption({label: 'Oldest first'});
  await expect(rows.first()).toHaveText('Studio 0');
  await page.getByLabel('Sort applications').selectOption({label: 'Group by month'});
  await expect(page.getByText('February 2026')).toBeVisible();
  await expect(page.getByText('January 2026')).toBeVisible();
  await page.getByRole('searchbox').fill('studio 41');
  await expect(rows.last()).toHaveText('Studio 41');
  await page.getByRole('searchbox').clear();
  await page.getByRole('button', {name:'No reply'}).click();
  await expect(rows.last()).toHaveText('Studio 0');
  await expect(page.getByRole('cell', {name: 'Browser'})).toHaveCount(1);
  await expect(page.getByRole('img', {name: 'Application outcomes'})).toBeVisible();
  await expect(page.locator('figcaption')).toContainText('43 applications. 42 applied, 1 with no reply after 21 days');
});

test('Review activity lets the keyboard open a row independently of the employer link', async ({page, context}) => {
  await mockWorkspace(page);
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  const job = {company:'Demo', title:'Engineer', ats:'icims', url:'https://manual.icims.com/jobs/1'};
  const pipeline = ['needs_manual', 'skipped', 'submitted'].map(status => ({id: status, status, job}));
  await page.route('**/api/apply-deck?all_searches=true', route => route.fulfill({json: {pipeline}}));
  await page.route('**/api/apply-deck/manual-materials**', route => route.fulfill({json: {answers:{}, letter:''}}));
  await page.goto('/apply/activity');
  const table = page.getByRole('table', {name:'Review activity'});
  await expect(table.getByRole('link', {name:'Apply on the company site'})).toHaveAttribute('href', job.url);
  const report = await new AxeBuilder({page}).include('#pipeline').analyze();
  expect(report.violations).toEqual([]);
  await table.locator('summary').first().press('Enter');
  await expect(table.getByRole('button', {name: 'Find recruiter'})).toBeVisible();
  await page.getByLabel('Filter by status').selectOption({label:'Skipped'});
  const disclosure = table.locator('summary');
  await disclosure.press('Enter');
  await expect(table.getByRole('link', {name:'Open job posting'})).toBeVisible();
  await page.getByRole('button',{name:'Copy list'}).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('Demo · Engineer · Skipped');
});

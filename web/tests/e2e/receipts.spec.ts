import { expect, test } from '@playwright/test';
import { mockWorkspace } from '../fixtures/workspace';

test('Tracker opens each attempt without counting a dry run as an application', async ({page}) => {
  await mockWorkspace(page);
  const job = {company: 'Fixture Studio', title: 'Engineer'};
  const finished_at = '2026-12-20T16:30:00Z';
  const receipts = ['live', 'dry_run'].map(mode => ({
    id: mode, application_id: 'one', company: job.company, role: job.title, finished_at,
    mode, final_status: mode === 'live' ? 'submitted' : 'dry_run_filled', flag_count: 0,
  }));
  await page.route('**/api/applications/history', route => route.fulfill({json: {
    receipts, applications: [{id: 'one', job, status: 'submitted', submitted_at: finished_at}],
  }}));
  await page.route('**/api/tracker/receipts/*', route => {
    const attempt = receipts.find(r => route.request().url().endsWith('/' + r.id))!;
    return route.fulfill({json: {
      ...attempt, approved_at: finished_at, flags: [], attachments: [],
      evidence: attempt.mode === 'live' ? {kind: 'browser_confirmation', text: 'Application received'} : {},
      fields: [{id: 'one', label: 'City', approved_value: 'Chicago', readback_value: 'Evanston', readback_status: 'mismatch'}],
    }});
  });
  await page.route('**/api/tracker/receipts/dry_run/flags', route => {
    expect(route.request().postDataJSON()).toEqual({field_id: 'one', note: 'Wrong city'});
    receipts[1].flag_count = 1;
    return route.fulfill({json: [{field_id: 'one', note: 'Wrong city'}]});
  });
  await page.goto('/tracker');
  const table = page.getByRole('table', {name: 'Applications'});
  await expect(table.getByRole('rowheader')).toHaveCount(1);
  await table.getByText('Engineer').click();
  const panel = page.getByRole('dialog');
  await panel.getByText('Confirmation text').click();
  await expect(panel).toContainText('Application received');
  await page.keyboard.press('Escape');
  const dry = page.getByRole('button', {name: /Not sent/});
  await dry.click();
  await expect(panel).toContainText('Evanston');
  await panel.getByText('Flag mistake').last().click();
  await panel.getByLabel('Mistake note').fill('Wrong city');
  await panel.getByText('Save flag').click();
  await expect(panel).toContainText('Flagged · Wrong city');
  await expect(dry).toContainText('Flagged');
});

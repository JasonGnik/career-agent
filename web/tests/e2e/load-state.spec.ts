import { expect, test } from '@playwright/test';

for (const [path, endpoint, response, heading] of [
  ['/', '/profile/intake/status', { started: true }, 'Today'],
  ['/tracker', '/applications/history', { applications: [] }, 'No applications yet.'],
  ['/apply/activity', '/apply-deck?all_searches=true', { cards: [] }, 'Review activity'],
  ['/apply', '/apply-deck', { cards: [], counts: {}, submit_enabled: false }, 'No jobs to review.'],
] as const) {
  test(path + ' recovers from a failed load without implying an empty workspace', async ({ page }) => {
    let failed = true;
    await page.route('**/api/applications/history', route => route.fulfill({json:{application_tracker:{current:{},no_response:0}}}));
    if (path === '/') await page.route('**/api/apply-deck', route => route.fulfill({json:{cards:[]}}));
    await page.route('**/api' + endpoint, route => failed
      ? route.fulfill({ status: 500, json: { detail: 'Internal Server Error' } })
      : route.fulfill({ json: response }));
    await page.goto(path);
    await expect(page.locator('main').getByRole('alert')).toContainText('Your saved work is unchanged');
    await expect(page.getByText(/Loading applications|Create your job search profile|Internal Server Error/)).toHaveCount(0);
    failed = false;
    await page.getByRole('button', { name: 'Try again' }).click();
    if (path === '/apply/activity') await expect(page.getByText('No application activity yet.')).toBeVisible();
    await expect(page.getByRole('heading', { name: heading })).toBeVisible();
    await expect(page.locator('main').getByRole('alert')).toHaveCount(0);
  });
}

test('reconnecting while the server is down leaves a usable retry', async ({ page, context }) => {
  await page.route('**/api/apply-deck', route => route.fulfill({ status: 500 }));
  await page.goto('/apply');
  const alert = page.locator('main').getByRole('alert');
  await expect(alert).toContainText('Couldn’t load applications');
  await context.setOffline(true);
  await expect(alert).toContainText('You’re offline');
  await context.setOffline(false);
  await expect(alert).toContainText('Couldn’t load applications');
  await expect(alert.getByRole('button', { name: 'Try again' })).toBeEnabled();
});

test('labeling is unavailable in a standard workspace', async ({ page }) => {
  test.skip(process.env.NEXT_PUBLIC_CAREER_LABEL_JOBS === '1');
  await page.route('**/api/**', route => route.abort());
  await page.goto('/finder/label');
  await expect(page).toHaveURL(/finder[?]view=applications/);
  await expect(page.getByText(/python -m/)).toHaveCount(0);
});

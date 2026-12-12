import { expect, test } from '@playwright/test';

test('all workspace routes use the application review background', async ({ page }) => {
  await page.route('**/api/**', route => route.abort());
  for (const path of ['/apply', '/', '/interview', '/settings', '/finder', '/finder/label', '/tracker']) {
    await page.goto(path);
    await expect(page.locator('body'), path).toHaveCSS('background-color', 'rgb(12, 12, 12)');
  }
});

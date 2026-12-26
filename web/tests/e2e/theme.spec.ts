import { expect, test } from '@playwright/test';

test('all workspace routes use the application review background', async ({ page }) => {
  await page.route('**/api/**', route => route.abort());
  for (const path of ['/apply', '/', '/interview', '/settings', '/finder', '/finder/label', '/tracker', '/costs']) {
    await page.goto(path);
    await expect(page.locator('body'), path).toHaveCSS('background-color', 'rgb(12, 12, 12)');
  }
});

test('primary navigation stays in place and uses mint only during interaction', async ({page}) => {
  await page.route('**/api/**', route => route.abort());
  const nav = page.getByRole('navigation', {name: 'Primary'});
  const tabs = nav.getByRole('link');
  const mint = 'rgb(159, 230, 195)';
  for (const width of [900, 1024, 1440]) {
    await page.setViewportSize({width, height: 900});
    await page.goto('/interview');
    await expect(tabs).toHaveCount(6);
    await page.evaluate(() => document.fonts.ready);
    const positions = () => tabs.evaluateAll(links => links.map(a => a.getBoundingClientRect().toJSON()));
    const initial = await positions();
    for (const name of ['Find jobs', 'Review', 'Tracker', 'Costs', 'Settings', 'Interview']) {
      const link = nav.getByRole('link', {name, exact: true});
      await link.hover();
      await expect(link).toHaveCSS('color', mint);
      expect(await positions()).toEqual(initial);
      await link.click();
      await page.mouse.move(1, 1);
      await expect(link).toHaveAttribute('aria-current', 'page');
      await expect(link).toHaveCSS('color', 'rgb(245, 245, 245)');
      expect(await positions()).toEqual(initial);
    }
    await page.getByRole('link', {name: 'Career Agent home'}).focus();
    await page.keyboard.press('Tab');
    await expect(nav.locator(':focus-visible')).toHaveCSS('outline-color', mint);
  }
});

test('compact navigation keeps the header on one line and preserves the selected search', async ({page}) => {
  await page.route('**/api/**', route => route.abort());
  for (const width of [360, 760, 899]) {
    await page.setViewportSize({width, height:900});
    await page.goto('/apply?search_id=design');
    const menu = page.getByRole('button', {name:'Navigation'});
    await expect(menu).toBeVisible();
    await menu.focus();
    await page.keyboard.press('Enter');
    const links = page.getByRole('navigation', {name:'Navigation'}).getByRole('link');
    await expect(links).toHaveCount(6);
    await expect(links.filter({hasText:'Find jobs'})).toHaveAttribute('href', '/finder?view=applications&search_id=design');
    await page.keyboard.press('Escape');
    await expect(menu).toBeFocused();
    expect(await page.locator('.command-bar').evaluate(el => el.getBoundingClientRect().height)).toBeLessThan(60);
  }
});

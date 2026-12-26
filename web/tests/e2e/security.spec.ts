import { expect, test } from '@playwright/test';

test('each document gets a fresh nonce and blocks untrusted scripts', async ({ page }) => {
  const first = await page.goto('/');
  const policy = first!.headers()['content-security-policy'];
  expect(policy).toContain("frame-ancestors 'none'");
  expect(first!.headers()['referrer-policy']).toBe('no-referrer');
  expect(first!.headers()['x-content-type-options']).toBe('nosniff');

  const second = await page.reload();
  expect(second!.headers()['content-security-policy']).not.toEqual(policy);
  await expect(page.locator('script[nonce]').first()).toBeAttached();
  const ran = await page.evaluate(() => {
    const script = document.createElement('script');
    script.textContent = 'document.body.dataset.untrusted = "ran"';
    document.head.append(script);
    return document.body.dataset.untrusted;
  });
  expect(ran).toBeUndefined();
});

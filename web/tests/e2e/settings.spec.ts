import { expect, test } from '@playwright/test';

test('provider setup keeps saved keys write-only and checks Gmail on request', async ({ page }) => {
  const settings = {
    model_provider: 'anthropic', anthropic_key_set: false, tavily_key_set: false,
    run_cap_usd: null, total_cap_usd: null, input_rate: null, output_rate: null,
    live_enabled: false, locked: [], read_only: false, gmail_connected: false, gmail_configured: true,
  };
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/settings', route => {
    if (route.request().method() === 'PATCH') {
      expect(route.request().postDataJSON()).toEqual({
        model_provider: 'codex', anthropic_api_key: 'synthetic', run_cap_usd: 1.5, total_cap_usd: 5,
      });
      Object.assign(settings, { model_provider: 'codex', anthropic_key_set: true, run_cap_usd: 1.5, total_cap_usd: 5 });
    }
    return route.fulfill({ json: settings });
  });
  await page.route('**/api/settings/gmail/connect', route =>
    route.fulfill({ json: { url: 'https://accounts.google.com/fixture' } }));
  await page.route('**/api/settings/gmail/check', route => route.fulfill({ json: { connected: true } }));

  await page.goto('/');
  await page.getByRole('link', { name: 'Settings' }).click();
  await page.getByRole('radio', { name: 'Codex CLI' }).check();
  const key = page.getByLabel('Anthropic API key');
  await key.fill('synthetic');
  await page.getByLabel('Per run (USD)').fill('1.5');
  await page.getByLabel('Total (USD)').fill('5');
  await page.getByRole('button', { name: 'Save settings' }).click();
  await expect(page.getByText('Settings saved')).toBeVisible();
  await expect(key).toHaveValue('');
  await page.reload();
  await expect(page.getByRole('radio', { name: 'Codex CLI' })).toBeChecked();
  await expect(key).toHaveValue('');
  await expect(key).toHaveAttribute('placeholder', 'Set');
  await page.getByRole('button', { name: 'Connect Gmail' }).click();
  await expect(page.getByRole('link', { name: 'Continue to Google' })).toHaveAttribute('href', 'https://accounts.google.com/fixture');
  await page.getByRole('button', { name: 'Check connection' }).click();
  await expect(page.getByText('Connected', { exact: true })).toBeVisible();
  await expect(page.getByRole('link', { name: /Daily apply cap/ })).toHaveAttribute('href', '/interview#automation');
});

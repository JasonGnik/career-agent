import { expect, test } from '@playwright/test';

test('provider setup keeps saved keys write-only and checks Gmail on request', async ({ page }) => {
  const settings = {
    model_provider: 'codex', model: 'sample-model', codex_available: true, anthropic_key_set: false, tavily_key_set: false,
    run_cap_usd: 1, total_cap_usd: 10, input_rate: 0.1, output_rate: 0.5,
    live_enabled: false, submit_enabled: false, locked: [], read_only: false, gmail_connected: false, gmail_configured: true,
  };
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/settings', route => {
    if (route.request().method() === 'PATCH') {
      expect(route.request().postDataJSON()).toEqual({
        model_provider: 'anthropic', anthropic_api_key: 'synthetic', run_cap_usd: 1.5, total_cap_usd: 5,
        input_rate: 0.1, output_rate: 0.5, live_enabled: true, confirm_live: true,
      });
      Object.assign(settings, { model_provider: 'anthropic', live_enabled: true, anthropic_key_set: true, run_cap_usd: 1.5, total_cap_usd: 5 });
    }
    return route.fulfill({ json: settings });
  });
  await page.route('**/api/settings/test', route => {
    expect(route.request().postDataJSON()).toEqual({ model_provider: 'anthropic', anthropic_api_key: 'synthetic' });
    return route.fulfill({ json: { ok: true, code: 'ok', message: 'Key accepted.' } });
  });
  await page.route('**/api/settings/gmail/connect', route =>
    route.fulfill({ json: { url: 'https://accounts.google.com/fixture' } }));
  await page.route('**/api/settings/gmail/check', route => route.fulfill({ json: { connected: true } }));

  await page.goto('/');
  await page.getByRole('link', { name: 'Settings' }).click();
  await expect(page.getByText(/Codex CLI detected/)).toBeVisible();
  await page.getByRole('radio', { name: 'Anthropic' }).check();
  const key = page.getByLabel('Anthropic API key');
  await key.fill('synthetic');
  await page.getByRole('button', { name: 'Test connection' }).click();
  await expect(page.getByText('Key accepted.')).toBeVisible();
  await expect(key).toHaveValue('synthetic');
  await expect(page.getByLabel('Per run (USD)')).toHaveValue('1');
  await expect(page.getByLabel('Total (USD)')).toHaveValue('10');
  await page.getByLabel('Per run (USD)').fill('1.5');
  await page.getByLabel('Total (USD)').fill('5');
  const save = page.getByRole('button', { name: 'Save settings' });
  await page.getByRole('switch', { name: 'Live mode' }).check();
  await save.click();
  await expect(page.getByRole('main').getByRole('alert')).toContainText('Enable live mode for Anthropic?');
  await page.getByRole('button', { name: 'Cancel' }).click();
  expect(settings.live_enabled).toBe(false);
  await save.click();
  await page.getByRole('button', { name: 'Confirm and save' }).click();
  await expect(page.getByText('Settings saved')).toBeVisible();
  await expect(key).toHaveValue('');
  await page.reload();
  await expect(page.getByRole('radio', { name: 'Anthropic' })).toBeChecked();
  await expect(page.getByRole('switch', { name: 'Live mode' })).toBeChecked();
  await expect(page.getByRole('navigation', { name: 'Primary' }).getByRole('link', { name: 'Apply' })).toBeVisible();
  await expect(page.getByText('Dry-run · Submission disabled')).toBeVisible();
  await expect(key).toHaveValue('');
  await expect(key).toHaveAttribute('placeholder', 'Set');
  await page.getByRole('button', { name: 'Connect Gmail' }).click();
  await expect(page.getByRole('link', { name: 'Continue to Google' })).toHaveAttribute('href', 'https://accounts.google.com/fixture');
  await page.getByRole('button', { name: 'Check connection' }).click();
  await expect(page.getByText('Connected', { exact: true })).toBeVisible();
  await expect(page.getByRole('link', { name: /Daily apply cap/ })).toHaveAttribute('href', '/interview#automation');
});

test('onboarding checks CLI installation and sign-in again without saving or restarting', async ({ page }) => {
  const checks = [
    { ok: false, code: 'missing_cli', message: 'Install Codex CLI.' },
    { ok: false, code: 'unauthenticated_cli', message: 'Sign in with ChatGPT.' },
    { ok: true, code: 'ok', message: 'Signed in.' },
  ];
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/profile/onboarding', route => route.fulfill({ json: { questions: [], documents: [] } }));
  await page.route('**/api/settings', route => {
    expect(route.request().method()).toBe('GET');
    return route.fulfill({ json: {
      model_provider: 'anthropic', model: 'sample-model', live_enabled: false,
      codex_available: false, locked: [], read_only: false,
      run_cap_usd: 1, total_cap_usd: 10, input_rate: 0.1, output_rate: 0.5,
    } });
  });
  await page.route('**/api/settings/test', route => {
    expect(route.request().postDataJSON()).toEqual({ model_provider: 'codex' });
    return route.fulfill({ json: checks.shift() });
  });
  await page.goto('/interview');
  await page.getByRole('button', { name: /connect a model/ }).click();
  await page.getByRole('radio', { name: 'Codex CLI' }).check();
  const check = page.getByRole('button', { name: 'Test connection' });
  await check.click();
  await expect(page.getByRole('main').getByRole('alert')).toHaveText('Install Codex CLI.');
  await expect(page.getByText(/Codex CLI not found/)).toBeVisible();
  await check.click();
  await expect(page.getByRole('main').getByRole('alert')).toHaveText('Sign in with ChatGPT.');
  await expect(page.getByText(/Codex CLI detected/)).toBeVisible();
  await check.click();
  await expect(page.getByRole('status')).toHaveText('Signed in.');
  await expect(page.getByRole('switch', { name: 'Live mode' })).not.toBeChecked();
});

test('new providers show CLI login instructions and save OpenAI settings without echoing the key', async ({ page }) => {
  const settings = {
    model_provider: 'claude', locked: [], read_only: false, live_enabled: false,
    anthropic_key_set: false, openai_key_set: false, tavily_key_set: false,
    run_cap_usd: null, total_cap_usd: null, input_rate: null, output_rate: null,
    gmail_connected: false, gmail_configured: false,
  };
  await page.route('**/api/settings', route => {
    if (route.request().method() === 'PATCH') {
      expect(route.request().postDataJSON()).toEqual({
        model_provider: 'openai', openai_api_key: 'fixture', run_cap_usd: 1, total_cap_usd: 5,
        input_rate: 1, output_rate: 5,
      });
      Object.assign(settings, { model_provider: 'openai', openai_key_set: true });
    }
    return route.fulfill({ json: settings });
  });
  await page.goto('/settings');
  await expect(page.getByRole('radio', { name: 'Claude Code CLI' })).toBeChecked();
  await expect(page.getByText('claude auth login')).toBeVisible();
  await page.getByRole('radio', { name: 'OpenAI' }).check();
  await page.getByText('OpenAI rates per million tokens').click();
  const key = page.getByLabel('OpenAI API key');
  await key.fill('fixture');
  for (const [label, value] of Object.entries({ 'Per run': '1', Total: '5', Input: '1', Output: '5' })) {
    await page.getByLabel(label + ' (USD)').fill(value);
  }
  await page.getByRole('button', { name: 'Save settings' }).click();
  await expect(page.getByText('Settings saved')).toBeVisible();
  await expect(key).toHaveValue('');
  await page.reload();
  await expect(page.getByRole('radio', { name: 'OpenAI' })).toBeChecked();
  await expect(key).toHaveAttribute('placeholder', 'Set');
});

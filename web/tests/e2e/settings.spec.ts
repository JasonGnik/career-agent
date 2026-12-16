import { expect, test } from '@playwright/test';

test('provider setup keeps saved keys write-only and checks Gmail on request', async ({ page }) => {
  const settings = {
    model_provider: 'codex', model: 'sample-model', codex_available: true, anthropic_key_set: false,
    run_cap_usd: 1, total_cap_usd: 10, input_rate: 0.1, output_rate: 0.5,
    live_enabled: true, submit_enabled: false, locked: [], read_only: false, gmail_connected: false, gmail_configured: true,
  };
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/settings', route => {
    if (route.request().method() === 'PATCH') {
      expect(route.request().postDataJSON()).toEqual({
        model_provider: 'anthropic', anthropic_api_key: 'synthetic', run_cap_usd: 1.5, total_cap_usd: 5,
        input_rate: 0.1, output_rate: 0.5,
      });
      Object.assign(settings, { model_provider: 'anthropic', anthropic_key_set: true, run_cap_usd: 1.5, total_cap_usd: 5 });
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
  await expect(page.getByRole('switch', { name: 'Live mode' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Save settings' }).click();
  await expect(page.getByText('Settings saved')).toBeVisible();
  await expect(key).toHaveValue('');
  await page.reload();
  await expect(page.getByRole('radio', { name: 'Anthropic' })).toBeChecked();
  await expect(page.getByRole('navigation', { name: 'Primary' }).getByRole('link', { name: 'Review' })).toBeVisible();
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
  await page.route('**/api/profile/letter', route => route.fulfill({
    json: { cover_letters: true, cover_letter_voice: 'Friendly' },
  }));
  await page.route('**/api/profile/onboarding', route => route.fulfill({ json: { questions: [], documents: [] } }));
  await page.route('**/api/settings', route => {
    expect(route.request().method()).toBe('GET');
    return route.fulfill({ json: {
      model_provider: 'anthropic', model: 'sample-model', live_enabled: true,
      codex_available: false, locked: [], read_only: false,
      run_cap_usd: 1, total_cap_usd: 10, input_rate: 0.1, output_rate: 0.5,
    } });
  });
  await page.route('**/api/settings/test', route => {
    expect(route.request().postDataJSON()).toEqual({ model_provider: 'codex' });
    return route.fulfill({ json: checks.shift() });
  });
  await page.goto('/interview#provider');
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
});

test('new providers show CLI login instructions and save OpenAI settings without echoing the key', async ({ page }) => {
  const settings = {
    model_provider: 'claude', locked: [], read_only: false, live_enabled: true,
    anthropic_key_set: false, openai_key_set: false,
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

test('active provider and local CLI login state remain distinct from an unsaved selection', async ({page}) => {
  await page.route('**/api/settings', r => r.fulfill({json:{
    model_provider:'anthropic', locked:[], read_only:false, live_enabled:true, codex_available:true,
    run_cap_usd:1, total_cap_usd:10, input_rate:1, output_rate:5,
  }}));
  await page.route('**/api/settings/cli', r => r.fulfill({json:{codex:'ok', claude:'missing_cli'}}));
  await page.goto('/settings');
  await page.getByRole('radio', {name:'Codex CLI'}).check();
  await expect(page.getByText('Active provider · Anthropic')).toBeVisible();
  await expect(page.getByText('Codex CLI · Signed in')).toBeVisible();
  await expect(page.getByText('Claude Code CLI · Not installed')).toBeVisible();
});

test('Gmail can switch to Composio during onboarding and retain it in Settings', async ({page}) => {
  const settings = {
    model_provider: 'anthropic', locked: [], read_only: false, live_enabled: true,
    gmail_provider: 'direct', gmail_connected: true, composio_configured: true, gmail_configured: true,
  };
  await page.route('**/api/**', r => r.abort());
  await page.route('**/api/profile/onboarding', r => r.fulfill({json: {questions: [], documents: []}}));
  await page.route('**/api/settings', r => r.fulfill({json: settings}));
  await page.route('**/api/settings/gmail/connect?provider=composio', r =>
    r.fulfill({json: {url: 'https://connect.composio.dev/link/ln_fixture'}}));
  await page.route('**/api/settings/gmail/check?provider=composio', r => {
    settings.gmail_provider = 'composio';
    return r.fulfill({json: {connected: true}});
  });
  await page.goto('/interview#provider');
  const composio = page.getByRole('radio', {name: 'Composio'});
  await composio.check();
  await expect(page.getByText(/Direct OAuth stays active/)).toBeVisible();
  await page.getByRole('button', {name: 'Connect Gmail'}).click();
  await expect(page.getByRole('link', {name: 'Continue to Composio'}))
    .toHaveAttribute('href', 'https://connect.composio.dev/link/ln_fixture');
  await page.getByRole('button', {name: 'Check connection'}).click();
  await expect(page.getByRole('button', {name: 'Reconnect'})).toBeVisible();
  await page.goto('/settings');
  await expect(composio).toBeChecked();
  await expect(page.getByText(/Messages and codes pass through Composio/)).toBeVisible();
});

test('cover letter style survives disabling letters and reloading settings', async ({ page }) => {
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/settings', route => route.fulfill({ json: {
    model_provider: 'anthropic', model: 'sample-model', locked: [], live_enabled: true,
  } }));
  let letter = { cover_letters: true, cover_letter_voice: 'Direct and professional' };
  await page.route('**/api/profile/letter', route => {
    if (route.request().method() === 'POST') letter = route.request().postDataJSON();
    return route.fulfill({ json: letter });
  });
  await page.goto('/settings');
  const voice = page.getByLabel('Writing style');
  const letters = page.getByLabel('Include a cover letter');
  await voice.fill('Warm and specific');
  await letters.uncheck();
  await page.getByRole('button', { name: 'Save cover letter settings' }).click();
  await expect(page.getByText('Cover letter settings saved.')).toBeVisible();
  await page.reload();
  await expect(letters).not.toBeChecked();
  await expect(voice).toHaveValue('Warm and specific');
  expect(letter).toEqual({ cover_letters: false, cover_letter_voice: 'Warm and specific' });
});

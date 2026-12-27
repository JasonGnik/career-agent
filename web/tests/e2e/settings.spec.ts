import { expect, test } from '@playwright/test';

test('guided setup checks a code and connects in one action without reading it back', async ({ page }) => {
  const settings = {
    model_provider: 'codex', model: 'sample-model', codex_available: true, anthropic_key_set: false,
    run_cap_usd: 1, total_cap_usd: 10, input_rate: 0.1, output_rate: 0.5,
    live_enabled: true, submit_enabled: false, locked: [], read_only: false,
  };
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/settings', route => route.fulfill({ json: settings }));
  await page.route('**/api/settings/connect', route => {
    expect(route.request().postDataJSON()).toEqual({ model_provider: 'anthropic', anthropic_api_key: 'synthetic' });
    Object.assign(settings, { model_provider: 'anthropic', anthropic_key_set: true });
    return route.fulfill({ json: settings });
  });

  await page.goto('/');
  await page.getByRole('link', { name: 'Settings' }).click();
  await expect(page.getByText('Practice mode')).toBeVisible();
  await expect(page.getByText('This setting is managed on this computer.')).toBeVisible();
  await page.getByRole('link', {name:'Advanced'}).click();
  await page.getByRole('radio', { name: 'Anthropic' }).check();
  await page.getByRole('button', { name: 'Add Anthropic key' }).click();
  await expect(page.getByRole('link', { name: 'Open Claude Console' }))
    .toHaveAttribute('href', 'https://platform.claude.com/keys/api-keys');
  const code = page.getByLabel('Paste your Anthropic API key');
  await code.fill('synthetic');
  await page.getByRole('button', { name: 'Connect Anthropic', exact: true }).click();
  await expect(page.getByText('Anthropic connected.', { exact: true })).toBeVisible();
  await expect(code).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('radio', { name: 'Anthropic' })).toBeChecked();
  await expect(code).toHaveCount(0);
  const replace = page.getByRole('button', { name: 'Replace Anthropic key' });
  await replace.click();
  await expect(code).toHaveValue('');
  await expect(code).toBeFocused();
  await code.fill('replacement');
  await code.press('Escape');
  await expect(replace).toBeFocused();
  await replace.click();
  await expect(code).toHaveValue('');
});

test('Claude Console consent connects Anthropic without a pasted code', async ({ page, context }) => {
  const settings = {
    model_provider: 'anthropic', locked: [], read_only: false, live_enabled: true, anthropic_console_available: true,
  };
  const consentUrl = 'https://platform.claude.com/oauth/authorize?state=fixture';
  await context.route('https://platform.claude.com/oauth/authorize?state=fixture', route => route.fulfill({ body: 'Fixture consent' }));
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/settings', route => route.fulfill({ json: settings }));
  await page.route('**/api/settings/anthropic/sign-in', route => route.fulfill({ json: {
    status: 'pending', id: 'fixture', url: consentUrl,
  } }));
  await page.route('**/api/settings/anthropic/sign-in/fixture', route => route.fulfill({ json: { status: 'signed_in' } }));
  await page.route('**/api/settings/anthropic/sign-in/fixture/activate', route => {
    expect(route.request().postData()).toBeNull();
    return route.fulfill({ json: { ...settings, anthropic_console_connected: true } });
  });
  await page.goto('/settings#advanced');
  const popup = context.waitForEvent('page');
  await page.getByRole('button', { name: 'Sign in to Claude Console' }).click();
  await expect((await popup).getByText('Fixture consent')).toBeVisible();
  await expect(page.getByText('Anthropic connected.', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Reconnect Claude Console' })).toBeVisible();
});

test('onboarding checks CLI installation and sign-in again without saving or restarting', async ({ page }) => {
  const checks = [
    { ok: false, code: 'missing_cli', message: 'Install Codex CLI.' },
    { ok: false, code: 'unauthenticated_cli', message: 'Sign in with ChatGPT.' },
    { ok: true, code: 'ok', message: 'Signed in.' },
  ];
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/apply-deck/letter-policy', route => route.fulfill({
    json: { mode: 'legacy', optional: false, text: '', has_pdf: false },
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
  await page.route('**/api/settings/monid', r => r.fulfill({json: {connected: false, managed: false, can_sign_in: false, workspaces: []}}));
  await page.route('**/api/recruiters/preferences', r => r.fulfill({json: {enabled: false, shared_background: false, job_limit: 30, available: true}}));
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

test('Codex opens browser consent and activates when the local CLI signs in', async ({ page, context }) => {
  const settings = {
    model_provider: 'anthropic', locked: [], read_only: false, live_enabled: true, codex_available: true,
  };
  await context.route('https://auth.openai.com/**', route => route.fulfill({ body: 'Fixture consent' }));
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/settings', route => route.fulfill({ json: settings }));
  await page.route('**/api/settings/codex/sign-in', route => route.fulfill({ json: {
    status: 'pending', id: 'attempt', url: 'https://auth.openai.com/oauth/authorize?state=fixture',
  } }));
  await page.route('**/api/settings/codex/sign-in/attempt', route => route.fulfill({ json: { status: 'signed_in' } }));
  await page.route('**/api/settings/connect', route => {
    expect(route.request().postDataJSON()).toEqual({ model_provider: 'codex' });
    return route.fulfill({ json: { ...settings, model_provider: 'codex' } });
  });
  await page.goto('/settings#advanced');
  await page.getByRole('radio', { name: 'Codex CLI' }).check();
  const popup = context.waitForEvent('page');
  await page.getByRole('button', { name: 'Connect Codex CLI' }).click();
  const consent = await popup;
  await expect(consent.getByText('Fixture consent')).toBeVisible();
  await expect(page.getByText('Codex CLI connected.')).toBeVisible();
  await expect(page.getByText('Active provider · Codex CLI')).toBeVisible();
});

test('new providers link to sign-in guidance and save OpenAI settings without echoing the key', async ({ page }) => {
  const settings = {
    model_provider: 'claude', locked: [], read_only: false, live_enabled: true,
    anthropic_key_set: false, openai_key_set: false,
    run_cap_usd: null, total_cap_usd: null, input_rate: null, output_rate: null,
    gmail_connected: false, gmail_configured: false,
  };
  await page.route('**/api/settings', route => {
    if (route.request().method() === 'PATCH') {
      if (!settings.openai_key_set) {
        expect(route.request().postDataJSON()).toEqual({ openai_api_key: 'fixture' });
        settings.openai_key_set = true;
        return route.fulfill({ json: settings });
      }
      expect(route.request().postDataJSON()).toEqual({
        model_provider: 'openai', run_cap_usd: 1, total_cap_usd: 5,
        input_rate: 1, output_rate: 5,
      });
      Object.assign(settings, { model_provider: 'openai', openai_key_set: true });
    }
    return route.fulfill({ json: settings });
  });
  await page.goto('/settings#advanced');
  await expect(page.getByRole('radio', { name: 'Claude Code CLI' })).toBeChecked();
  await expect(page.getByRole('link', {name:'Open the Claude Code setup guide'})).toBeVisible();
  await expect(page.getByText('claude auth login')).toHaveCount(0);
  await page.getByRole('button', { name: 'Add OpenAI key' }).click();
  await page.route('**/api/settings/test', route => {
    expect(route.request().postDataJSON()).toEqual({ model_provider: 'openai', openai_api_key: 'fixture' });
    return route.fulfill({ json: { ok: true } });
  });
  const key = page.getByLabel('Paste your OpenAI API key');
  await key.fill('fixture');
  await page.getByRole('button', { name: 'Save key' }).click();
  await expect(key).toHaveCount(0);
  await expect(page.getByRole('radio', { name: 'Claude Code CLI' })).toBeChecked();
  await page.getByRole('radio', { name: 'OpenAI' }).check();
  await page.getByText('Models and spending limits').click();
  await page.getByText('OpenAI rates per million tokens').click();
  for (const [label, value] of Object.entries({ 'Per run': '1', Total: '5', Input: '1', Output: '5' })) {
    await page.getByLabel(label + ' (USD)').fill(value);
  }
  await page.getByRole('button', { name: 'Save settings' }).click();
  await expect(page.getByText('Settings saved')).toBeVisible();
  await expect(key).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('radio', { name: 'OpenAI' })).toBeChecked();
  await expect(page.getByRole('button', { name: 'Replace OpenAI key' })).toBeVisible();
});

test('Gemini guides the user to AI Studio and connects with their private code', async ({ page }) => {
  const settings = {
    model_provider: 'anthropic', locked: [], read_only: false, live_enabled: true,
    gemini_key_set: false, gemini_model: 'gemini-3.1-flash-lite',
  };
  await page.route('**/api/settings', route => route.fulfill({ json: settings }));
  await page.route('**/api/settings/connect', route => {
    expect(route.request().postDataJSON()).toEqual({ model_provider: 'gemini', gemini_api_key: 'fixture' });
    return route.fulfill({ json: { ...settings, model_provider: 'gemini', gemini_key_set: true } });
  });
  await page.goto('/settings#advanced');
  await page.getByRole('radio', { name: 'Gemini' }).check();
  await page.getByRole('button', { name: 'Add Gemini key' }).click();
  await expect(page.getByRole('link', { name: 'Open Google AI Studio' })).toHaveAttribute('href', 'https://aistudio.google.com/apikey');
  const code = page.getByLabel('Paste your Gemini API key');
  await code.fill('fixture');
  await page.getByRole('button', { name: 'Connect Gemini', exact: true }).click();
  await expect(page.getByText('Gemini connected.', { exact: true })).toBeVisible();
  await expect(code).toHaveCount(0);
});

test('active provider and local CLI login state remain distinct from an unsaved selection', async ({page}) => {
  await page.route('**/api/settings', r => r.fulfill({json:{
    model_provider:'anthropic', locked:[], read_only:false, live_enabled:true, codex_available:true,
    run_cap_usd:1, total_cap_usd:10, input_rate:1, output_rate:5,
  }}));
  await page.route('**/api/settings/cli', r => r.fulfill({json:{codex:'ok', claude:'missing_cli'}}));
  await page.goto('/settings#advanced');
  await page.getByRole('radio', {name:'Codex CLI'}).check();
  await expect(page.getByText('Active provider · Anthropic')).toBeVisible();
  await expect(page.getByText('Codex CLI · Signed in')).toBeVisible();
  await expect(page.getByText('Claude Code CLI · Not installed')).toBeVisible();
});

test('settings separates applying, connections and advanced options with keyboard links', async ({ page }) => {
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/settings', route => route.fulfill({ json: {
    model_provider: 'anthropic', model: 'sample-model', locked: [], live_enabled: true, submit_switch_available: true,
  } }));
  await page.goto('/settings');
  const nav = page.getByRole('navigation', {name:'Settings sections'});
  await expect(nav.locator('[aria-current=page]')).toHaveText('Applying');
  await expect(page.getByText('Enable real applications')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Models & spending' })).not.toBeVisible();
  await nav.getByRole('link', {name:'Connections'}).press('Enter');
  await expect(page.getByRole('heading', {name:'Gmail'})).toBeVisible();
  await expect(page.getByText(/We recommend Anthropic/)).toBeVisible();
  await nav.getByRole('link', {name:'Advanced'}).press('Enter');
  await expect(page.getByRole('heading', {name:'Models & spending'})).toBeVisible();
  await nav.getByRole('link', {name:'Applying'}).press('Enter');
  await expect(page.getByRole('link', { name: 'Job preferences and feedback' })).toHaveCount(0);
  await expect(page.getByRole('link', { name: /Daily cap and cover letter/ })).toHaveAttribute('href', '/interview#target');
});

test('Review saves Ember independently and clears the private key', async ({ page }) => {
  const settings = { model_provider: 'anthropic', locked: [], read_only: false, live_enabled: false,
    answer_provider: 'anthropic', answer_effort: 'low', meta_model_key_set: false };
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/settings', route => {
    if (route.request().method() === 'PATCH') {
      if (!settings.meta_model_key_set) {
        expect(route.request().postDataJSON()).toEqual({ meta_model_api_key: 'fixture' });
        settings.meta_model_key_set = true;
        return route.fulfill({ json: settings });
      }
      expect(route.request().postDataJSON()).toEqual({ model_provider: 'anthropic', answer_provider: 'meta',
        answer_effort: 'medium' });
      Object.assign(settings, { answer_provider: 'meta', answer_effort: 'medium', meta_model_key_set: true });
    }
    return route.fulfill({ json: settings });
  });
  await page.goto('/settings#advanced');
  await page.getByRole('button', { name: 'Add Meta Muse key' }).click();
  const key = page.getByLabel('Meta API key');
  await key.fill('fixture');
  await key.press('Enter');
  await expect(key).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('button', { name: 'Replace Meta Muse key' })).toBeVisible();
  await page.getByText('Models and spending limits').click();
  const selector = page.getByLabel('Review answer provider');
  await expect(selector).toHaveValue('anthropic');
  await selector.selectOption('meta');
  await page.getByLabel('Reasoning effort').selectOption('medium');
  await page.getByRole('button', { name: 'Save settings' }).click();
  await expect(page.getByText('Settings saved')).toBeVisible();
  await expect(key).toHaveCount(0);
  await page.reload();
  await expect(selector).toHaveValue('meta');
  await expect(key).toHaveCount(0);
  await expect(page.getByRole('radio', { name: 'Anthropic' })).toBeChecked();
});

test('saved keys and connections have a status and a deliberate action', async ({ page }) => {
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/settings', route => route.fulfill({ json: {
    model_provider: 'codex', locked: [], anthropic_key_set: true, openai_key_set: true,
    gemini_key_set: true, meta_model_key_set: true, gmail_connected: true, gmail_configured: true,
  } }));
  await page.route('**/api/settings/monid', route => route.fulfill({ json: {
    connected: true, managed: false, workspaces: [],
  } }));
  await page.goto('/settings#advanced');
  for (const name of ['Anthropic', 'OpenAI', 'Gemini', 'Meta Muse']) {
    const row = page.getByRole('group', { name: name + ' API key' });
    await expect(row.getByText('Key set')).toBeVisible();
    await expect(row.getByRole('button', { name: 'Replace ' + name + ' key' })).toBeVisible();
  }
  await page.getByRole('link', {name:'Connections'}).click();
  for (const name of ['Gmail', 'Monid']) {
    const row = page.getByRole('region', { name });
    await expect(row.getByText('Connected', { exact: true })).toBeVisible();
    await expect(row.getByRole('button', { name: /Replace|Disconnect/ })).toBeVisible();
  }
  await expect(page.locator('input[type=password]')).toHaveCount(0);
});

test('Monid can show verified work email for manual searches with automatic lookup off', async ({ page }) => {
  const preferences = {
    available: true, enabled: false, connected: true, shared_background: false,
    verify_work_email: false, searches_used: 0, search_limit: 30,
  };
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/settings', route => route.fulfill({ json: { locked: [], model_provider: 'anthropic' } }));
  await page.route('**/api/settings/monid', route => route.fulfill({ json: {
    connected: true, managed: false, workspaces: [],
  } }));
  await page.route('**/api/recruiters/preferences', route => {
    if (route.request().method() === 'PUT') {
      expect(route.request().postDataJSON()).toEqual({
        enabled: false, shared_background: false, verify_work_email: true,
      });
      preferences.verify_work_email = true;
    }
    return route.fulfill({ json: preferences });
  });
  await page.goto('/settings#monid');
  const monid = page.getByRole('region', { name: 'Monid' });
  await expect(monid.getByRole('switch')).toHaveCount(0);
  const email = monid.getByRole('checkbox', { name: 'Show verified work email' });
  await email.check();
  await expect(email).toBeEnabled();
  await page.reload();
  await expect(email).toBeChecked();
  await expect(monid.getByRole('switch')).toHaveCount(0);
});

for (const [name, url] of [
  ['Anthropic', 'https://platform.claude.com/keys/api-keys'],
  ['OpenAI', 'https://platform.openai.com/api-keys'],
  ['Gemini', 'https://aistudio.google.com/apikey'],
]) {
  test(`first run checks a pasted ${name} key, recovers and remembers the connection`, async ({ page, context }) => {
    const provider = name.toLowerCase();
    const settings = { model_provider: 'anthropic', locked: [], live_enabled: true };
    await page.route('**/api/profile/intake/status', route => route.fulfill({ json: { started: false } }));
    await page.route('**/api/settings', route => route.fulfill({ json: settings }));
    let attempts = 0;
    await page.route('**/api/settings/connect', route => {
      attempts++;
      expect(route.request().postDataJSON()).toEqual({
        model_provider: provider, [provider + '_api_key']: attempts === 1 ? 'expired' : 'fixture',
      });
      if (attempts === 1) return route.fulfill({ status: 409, json: { detail: 'Invalid or expired key.' } });
      Object.assign(settings, { model_provider: provider, [provider + '_key_set']: true });
      return route.fulfill({ json: settings });
    });
    await context.grantPermissions(['clipboard-read', 'clipboard-write']);
    await page.goto('/');
    const setup = page.getByRole('button', { name: 'Connect an AI provider' });
    await setup.click();
    await expect(page.getByText('Recommended')).toBeVisible();
    if (name !== 'Anthropic') await page.getByRole('button', { name: `Add ${name} key` }).click();
    const link = page.locator('a.primary-button');
    await expect(link).toHaveAttribute('href', url);
    await expect(link).toHaveAttribute('target', '_blank');
    const input = page.getByLabel(`Paste your ${name} API key`);
    await expect(input).toHaveAttribute('type', 'password');
    for (const text of ['expired', ' fixture ']) {
      await page.evaluate(value => navigator.clipboard.writeText(value), text);
      await input.press('Control+v');
      if (text === 'expired') await expect(page.locator('form').getByRole('alert')).toHaveText('Invalid or expired key.');
    }
    await expect(page.getByRole('status')).toHaveText(`${name} connected.`);
    await expect(input).toHaveCount(0);
    await expect(page.getByRole('link', { name: 'Set up your search' })).toHaveAttribute('href', '/finder?setup=1');
    expect(attempts).toBe(2);
    await page.reload();
    await expect(page.getByRole('link', { name: 'Start the interview' })).toBeVisible();
    await expect(setup).toHaveCount(0);
  });
}

test('usage counts start on request and disappear on reload', async ({ page }) => {
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/settings', route => route.fulfill({ json: {
    model_provider: 'codex', locked: [], read_only: false, live_enabled: false,
  } }));
  await page.goto('/settings#advanced');
  const panel = page.getByRole('region', { name: 'Usage summary' });
  const counts = panel.locator('pre');
  await expect(counts).toHaveCount(0);
  await panel.getByRole('button', { name: 'Start counting' }).click();
  await expect(counts).toHaveText('Interview 0 Finder 0 Review 0 Tracker 0');
  await page.getByRole('link', { name: 'Tracker', exact: true }).click();
  await expect(page).toHaveURL(/\/tracker$/);
  await page.getByRole('link', { name: 'Settings', exact: true }).click();
  await page.getByRole('link', { name: 'Advanced' }).click();
  await expect(counts).toHaveText('Interview 0 Finder 0 Review 0 Tracker 1');
  await page.reload();
  await expect(panel.getByRole('button', { name: 'Start counting' })).toBeVisible();
  await expect(counts).toHaveCount(0);
});

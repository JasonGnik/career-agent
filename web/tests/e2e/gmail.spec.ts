import { expect, test } from '@playwright/test';

const settingsDefaults = {
  model_provider: 'anthropic', locked: [], read_only: false, live_enabled: true,
  gmail_provider: 'direct', gmail_connected: false, composio_configured: true, gmail_configured: true,
};

test('Gmail opens Google from one click and connects automatically after consent', async ({ page, context }) => {
  const settings = { ...settingsDefaults, gmail_configured: false, composio_configured: false };
  await page.route('**/api/**', r => r.abort());
  await page.route('**/api/settings', r => r.fulfill({ json: settings }));
  await page.route('**/api/settings/gmail/client', r => {
    expect(r.request().method()).toBe('POST');
    expect(r.request().postData()).toContain('filename="client.json"');
    settings.gmail_configured = true;
    return r.fulfill({ json: { configured: true } });
  });
  await page.route('**/api/settings/gmail/connect', r =>
    r.fulfill({ json: { url: 'https://accounts.google.com/fixture', attempt: 'fixture' } }));
  await page.route('**/api/settings/gmail/connection/fixture?wait=true', r =>
    r.fulfill({ json: { status: settings.gmail_connected ? 'connected' : 'waiting' } }));
  await context.route('https://accounts.google.com/fixture', r =>
    r.fulfill({ contentType: 'text/html', body: '<button>Allow read-only access</button>' }));
  await page.goto('/settings#gmail');
  const gmail = page.getByRole('region', { name: 'Gmail' });
  await gmail.getByLabel('Choose your Google setup file').setInputFiles({
    name: 'client.json', mimeType: 'application/json', buffer: Buffer.from('{}'),
  });
  const [consent] = await Promise.all([
    context.waitForEvent('page'),
    gmail.getByRole('button', { name: 'Connect Gmail' }).click(),
  ]);
  await expect(gmail.getByText('Finish signing in with Google.')).toBeVisible();
  await consent.getByRole('button', { name: 'Allow read-only access' }).click();
  settings.gmail_connected = true;
  await expect(gmail.getByText('Connected', { exact: true })).toBeVisible();
  await consent.close();
  await page.reload();
  await expect(gmail.getByText('Connected', { exact: true })).toBeVisible();
});

test('Gmail switches to Composio only after verifying the new account during onboarding', async ({ page, context }) => {
  const settings = { ...settingsDefaults, gmail_connected: true };
  await page.route('**/api/**', r => r.abort());
  await page.route('**/api/profile/onboarding', r => r.fulfill({ json: { questions: [], documents: [] } }));
  await page.route('**/api/settings', r => r.fulfill({ json: settings }));
  await page.route('**/api/settings/gmail/connect?provider=composio', r =>
    r.fulfill({ json: { url: 'https://connect.composio.dev/link/ln_fixture', attempt: 'fixture' } }));
  await page.route('**/api/settings/gmail/connection/fixture?wait=true', r =>
    r.fulfill({ json: { status: settings.gmail_provider === 'composio' ? 'connected' : 'waiting' } }));
  await context.route('https://connect.composio.dev/link/ln_fixture', r =>
    r.fulfill({ contentType: 'text/html', body: '<button>Allow read-only access</button>' }));
  await page.goto('/interview#provider');
  await page.getByRole('link', {name:'Connections'}).click();
  const gmail = page.getByRole('region', { name: 'Gmail' });
  await gmail.getByRole('button', { name: 'Replace Gmail account' }).click();
  await gmail.getByText('Connection options').click();
  await gmail.getByRole('radio', { name: 'Composio' }).check();
  await expect(gmail.getByText(/Direct OAuth stays active/)).toBeVisible();
  const [consent] = await Promise.all([
    context.waitForEvent('page'),
    gmail.getByRole('button', { name: 'Connect Gmail' }).click(),
  ]);
  await consent.getByRole('button', { name: 'Allow read-only access' }).click();
  settings.gmail_provider = 'composio';
  await expect(gmail.getByRole('button', { name: 'Replace Gmail account' })).toBeVisible();
  await page.goto('/settings#gmail');
  await gmail.getByRole('button', { name: 'Replace Gmail account' }).click();
  await expect(gmail.getByRole('radio', { name: 'Composio' })).toBeChecked();
  await expect(gmail.getByText(/Messages and codes pass through Composio/)).toBeVisible();
});

test('Gmail keeps setup hidden until replacement, even without a setup file', async ({ page }) => {
  await page.route('**/api/**', r => r.abort());
  await page.route('**/api/settings', r => r.fulfill({ json: {
    ...settingsDefaults, gmail_connected: true, gmail_configured: false,
  } }));
  await page.goto('/settings#connections');
  const gmail = page.getByRole('region', { name: 'Gmail' });
  await expect(gmail.getByText('Connected', { exact: true })).toBeVisible();
  const setup = gmail.getByLabel('Choose your Google setup file');
  await expect(setup).toHaveCount(0);
  await gmail.getByRole('button', { name: 'Replace Gmail account' }).click();
  await expect(setup).toBeVisible();
  await gmail.getByRole('button', { name: 'Cancel' }).click();
  await expect(setup).toHaveCount(0);
  await expect(gmail.getByText('Connected', { exact: true })).toBeVisible();
});

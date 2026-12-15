import { expect, test, type Page } from '@playwright/test';
import type { Intake } from '../../app/interview/intake-fields';

test.use({
  launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] },
  permissions: ['microphone'],
});

const sample = { name: 'sample.txt', mimeType: 'text/plain', buffer: Buffer.from('Sample Candidate') };
const contact = { label: 'Legal name', group: 'About you', description: '', kind: 'text', options: {} } as const;
const years = { ...contact, group: 'Experience', kind: 'number', min: 0, max: 50, step: 1 } as const;
const click = (page: Page, name: string) => page.getByRole('button', { name, exact: true }).click();

const skip = (page: Page) => page.getByRole('link', { name: 'Skip the call, answer manually' });

async function setup(page: Page, keys = { gemini: true, openai: true }) {
  const draft: Intake = {
    fields: {
      legal_name: contact, 'years.experience': { ...years, label: 'Years of experience' },
      'years.stretch': { ...years, label: 'Extra years' }, city: { ...contact, label: 'Home city' },
    },
    missing: ['legal_name', 'years.experience', 'years.stretch', 'city'],
    values: {}, optional: [], issues: {}, manual: [], call_complete: false, confirmed: false,
  };
  const edits: unknown[] = [];
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/profile/voice', route => route.fulfill({ json: keys }));
  await page.route('**/api/profile/voice/usage', route => route.fulfill({ json: [] }));
  await page.route('**/api/profile/intake', route => {
    if (route.request().method() === 'POST') {
      const body = route.request().postDataJSON();
      edits.push(body);
      Object.assign(draft.values, body.edits);
      draft.missing = draft.missing.filter(key => !(key in draft.values));
      draft.manual = draft.manual.filter(key => !(key in draft.values));
      draft.confirmed = !!body.confirm;
    }
    return route.fulfill({ json: draft });
  });
  return { draft, edits };
}

test('no key prompts inline and saving just the selected key enables calls', async ({ page }) => {
  const keys = { gemini: false, openai: false };
  await setup(page, keys);
  await page.route('**/api/settings', route => {
    expect(route.request().method()).toBe('PATCH');
    expect(route.request().postDataJSON()).toEqual({ openai_api_key: 'fixture' });
    keys.openai = true;
    return route.fulfill({ json: { openai_key_set: true } });
  });
  await page.goto('/interview');
  await expect(page.getByLabel('Gemini API key')).toHaveAttribute('type', 'password');
  const start = page.getByRole('button', { name: 'Start call' });
  await expect(start).toBeDisabled();
  await expect(skip(page)).toBeVisible();
  await page.getByLabel('Voice model').selectOption('openai');
  await page.getByLabel('OpenAI API key').fill(' fixture ');
  await click(page, 'Save key');
  await expect(start).toBeEnabled();
  await expect(page.getByLabel('OpenAI API key')).toHaveCount(0);
  await page.reload();
  await expect(start).toBeEnabled();
  await expect(page.getByLabel('Voice model')).toHaveValue('openai');
});

test('an upgraded account with a Gemini key and no live flag overrides an unavailable preference', async ({ page }) => {
  await setup(page, { gemini: true, openai: false });
  await page.addInitScript(() => localStorage.setItem('career-voice-provider', 'openai'));
  await page.goto('/interview');
  await expect(page.getByRole('button', { name: 'Start call' })).toBeEnabled();
  await expect(page.getByLabel('Voice model')).toHaveValue('gemini');
  await expect(skip(page)).toBeVisible();
});

test('skip with no key opens every draft field and preserves résumé edits without a call', async ({ page }) => {
  const { draft } = await setup(page, { gemini: false, openai: false });
  await page.route('**/api/profile/voice/resume?provider=local', route => {
    draft.values.legal_name = 'Sample Candidate';
    draft.resume_fields = ['legal_name'];
    draft.resume_name = sample.name;
    draft.missing.shift();
    return route.fulfill({ json: draft });
  });
  const sessions: string[] = [];
  page.on('request', request => {
    if (request.url().endsWith('/voice/session')) sessions.push(request.url());
  });
  await page.goto('/interview');
  await expect(page.getByLabel('Gemini API key')).toBeVisible();
  await page.getByLabel('Resume file').setInputFiles(sample);
  await expect(page.getByText('Résumé saved')).toBeVisible();
  await skip(page).click();
  await expect(page).toHaveURL(/#review$/);
  await expect(page.getByRole('heading', { name: 'Review your profile' })).toBeVisible();
  for (const field of Object.values(draft.fields)) {
    await expect(page.getByRole('button', { name: new RegExp(field.label) })).toBeEnabled();
  }
  await page.getByRole('button', { name: /Legal name Sample Candidate From résumé/ }).click();
  await page.getByLabel('Legal name', { exact: true }).fill('Sample Applicant');
  await click(page, 'Save answer');
  await expect(page.getByRole('button', { name: /Legal name Sample Applicant/ })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button', { name: /Legal name Sample Applicant/ })).toBeVisible();
  expect(sessions).toEqual([]);
});

test('Gemini microphone stream, resume and manual handoff lead to a reviewed profile', async ({ page }) => {
  const { draft, edits } = await setup(page);
  draft.fields.linkedin_url = { ...contact, label: 'LinkedIn' };
  const profile = 'linkedin.com/in/synthetic-candidate';
  const answers = [{ field: 'years.experience', value: '2' }, { field: 'years.stretch', value: '3' }];
  const args = { answers, asked: ['years.experience'], manual: ['city'] };
  let audio = false;
  let sessions = 0;
  let turn = false;
  const usageMetadata = {
    promptTokenCount: 1000, responseTokenCount: 100,
    promptTokensDetails: [{ modality: 'TEXT', tokenCount: 900 }, { modality: 'AUDIO', tokenCount: 100 }],
    responseTokensDetails: [{ modality: 'AUDIO', tokenCount: 100 }],
  };
  const calls = new Set<string>();
  await page.route('**/api/profile/voice/usage', route => {
    if (route.request().method() === 'POST') {
      const { call_id, usage } = route.request().postDataJSON();
      if (usage) {
        expect(usage).toEqual(usageMetadata);
        calls.add(call_id);
      }
      return route.fulfill({ json: null });
    }
    return route.fulfill({ json: [...calls].map(id => ({
      id, model: 'gemini-4-live', created_at: '2026-12-10T10:00:00Z',
      input_tokens: 1000, output_tokens: 100, cost_usd: 0.002175,
    })) });
  });
  await page.route('**/api/profile/voice/resume?provider=gemini', route => {
    expect(route.request().headers()['content-type']).toContain('multipart/form-data');
    draft.values.legal_name = 'Sample Candidate';
    draft.missing.shift();
    draft.resume_name = sample.name;
    return route.fulfill({ json: draft });
  });
  await page.route('**/api/profile/voice/session', route => {
    expect(route.request().postDataJSON()).toEqual({ provider: 'gemini' });
    sessions++;
    return route.fulfill({ json: { token: 'fixture', setup: { model: 'test' } } });
  });
  await page.route('**/api/profile/voice/turn', route => {
    const submitted = route.request().postDataJSON();
    if (submitted.answers[0].field === 'linkedin_url') {
      expect(submitted).toEqual({ answers: [{ field: 'linkedin_url', value: 'https://' + profile }] });
      draft.values.linkedin_url = submitted.answers[0].value;
      draft.changed = ['linkedin_url'];
      return route.fulfill({ json: { draft, guidance: JSON.stringify({ invalid: [] }) } });
    }
    expect(route.request().postDataJSON()).toEqual(args);
    Object.assign(draft.values, { 'years.experience': 2, 'years.stretch': 3 });
    Object.assign(draft, { missing: ['city'], manual: ['city'], changed: answers.map(a => a.field), call_complete: true });
    return route.fulfill({ json: { draft, guidance: 'Ready for review' } });
  });
  await page.routeWebSocket(/generativelanguage\.googleapis\.com/, socket => {
    socket.onMessage(raw => {
      const message = JSON.parse(String(raw));
      if (message.setup) {
        socket.send(JSON.stringify({ setupComplete: {} }));
        socket.send(JSON.stringify({ usageMetadata }));
      }
      if (message.realtimeInput?.audio?.data) {
        audio = true;
        if (!turn) {
          turn = true;
          socket.send(JSON.stringify({ toolCall: { functionCalls: [{ name: 'record_turn', id: 'one', args }] } }));
        }
      }
      if (message.toolResponse) socket.send(JSON.stringify({
        serverContent: { outputTranscription: { text: 'Please check your home city.' }, turnComplete: true },
      }));
    });
  });
  await page.goto('/interview');
  await expect(page.getByLabel('Voice model')).toHaveValue('gemini');
  await expect(page.getByRole('button', { name: 'Start call' })).toBeEnabled();
  await page.getByLabel('Resume file').setInputFiles(sample);
  await expect(page.getByText('Résumé saved')).toBeVisible();
  await click(page, 'Start call');
  await expect(page.getByText('Please check your home city.')).toBeVisible();
  expect(audio).toBe(true);
  await expect(page.getByText(/Ready to review/)).toBeVisible();
  await page.getByLabel('Link type').selectOption('website');
  await page.getByLabel('Paste link').fill(profile);
  await expect(page.getByLabel('Link type')).toHaveValue('linkedin_url');
  await click(page, 'Save link');
  await expect(page.getByLabel('Paste link')).toHaveValue('');
  await expect(page.getByText(/LinkedIn · https:/)).toBeVisible();
  await click(page, 'Mute');
  await expect(page.getByText('Mic muted')).toBeVisible();
  await click(page, 'Unmute');
  await click(page, 'Pause call');
  await expect(page.getByRole('button', { name: 'Resume call' })).toBeVisible();
  await page.reload();
  await click(page, 'Resume call');
  await click(page, 'End & review');
  expect(sessions).toBe(2);
  await expect(page).toHaveURL(/#review$/);
  await page.getByText('Last call · $0.0022 estimated').click();
  await expect(page.getByText(/1,000 input \+ 100 output tokens/)).toHaveCount(2);
  const confirm = page.getByRole('button', { name: /Confirm profile/ });
  await expect(confirm).toBeDisabled();
  await expect(page.getByRole('button', { name: /Legal name Sample Candidate/ })).toBeVisible();
  await expect(page.getByRole('button', { name: /LinkedIn https:.*synthetic-candidate/ })).toBeVisible();
  await expect(page.getByRole('button', { name: /Years of experience 2/ })).toBeVisible();
  await page.getByRole('button', { name: /Extra years 3/ }).click();
  await page.getByRole('spinbutton').fill('4');
  await click(page, 'Save answer');
  await page.getByRole('button', { name: /Left for review 1/ }).click();
  await page.getByRole('button', { name: /Home city/ }).click();
  await page.getByLabel('Home city', { exact: true }).fill('Chicago');
  await click(page, 'Save answer');
  await expect(confirm).toBeEnabled();
  await page.reload();
  await expect(page.getByRole('button', { name: /Extra years 4/ })).toBeVisible();
  expect(edits).toEqual([{ edits: { 'years.stretch': 4 } }, { edits: { city: 'Chicago' } }]);
  await confirm.click();
  await expect(page).toHaveURL(/\/apply$/);
  expect(edits.at(-1)).toEqual({ confirm: true });
});

test('unavailable providers, failed import and denied microphone are recoverable on mobile', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await setup(page, { gemini: false, openai: true });
  await page.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = async () => { throw new DOMException('Denied', 'NotAllowedError'); };
  });
  await page.route('**/api/profile/voice/resume?provider=openai', route =>
    route.fulfill({ status: 422, json: { detail: 'File is unreadable.' } }));
  await page.goto('/interview');
  await expect(page.getByLabel('Voice model')).toHaveValue('openai');
  await expect(page.getByRole('button', { name: 'Start call' })).toBeEnabled();
  await page.getByLabel('Voice model').selectOption('gemini');
  await expect(page.getByLabel('Gemini API key')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Start call' })).toBeDisabled();
  await page.getByLabel('Voice model').selectOption('openai');
  await page.getByLabel('Resume file').setInputFiles(sample);
  await expect(page.getByRole('main').getByRole('alert')).toHaveText('File is unreadable.');
  await page.reload();
  await expect(page.getByLabel('Voice model')).toHaveValue('openai');
  await click(page, 'Start call');
  await expect(page.getByRole('main').getByRole('alert')).toContainText('Allow microphone access');
  await expect(page.getByRole('button', { name: 'Start call' })).toBeEnabled();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(360);
  await skip(page).click();
  await expect(page.getByRole('heading', { name: 'Review your profile' })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(360);
});

test('review reveals follow-up fields and protects unsaved changes across a validation error', async ({ page }) => {
  const { draft } = await setup(page);
  const group = 'For Sample · Developer';
  draft.fields = {
    form_country: { ...contact, group, label: 'Work country' },
    eeo_gender: { ...contact, group: 'Voluntary disclosures', label: 'Gender' },
  };
  draft.missing = [];
  draft.optional = ['form_country', 'eeo_gender'];
  await page.route('**/api/profile/intake', route => {
    const edits = route.request().postDataJSON()?.edits;
    if (edits?.form_country === '?') return route.fulfill({ status: 422, json: { detail: 'Please specify a country.' } });
    if (edits?.form_country) {
      draft.fields.form_sponsor = { ...contact, group, label: 'Sponsorship', description: 'For Spain.', kind: 'boolean' };
    }
    Object.assign(draft.values, edits);
    return route.fulfill({ json: draft });
  });
  await page.goto('/interview#review');
  await expect(page.getByText('Sponsorship')).toHaveCount(0);
  await page.getByRole('button', { name: /Work country/ }).click();
  const country = page.getByRole('textbox', { name: 'Work country' });
  await country.fill('?');
  await click(page, 'Save answer');
  await expect(page.getByRole('dialog').getByRole('alert')).toHaveText('Please specify a country.');
  await expect(country).toHaveValue('?');
  await country.fill('Spain');
  await click(page, 'Save answer');
  await page.getByRole('button', { name: /Sponsorship/ }).click();
  await expect(page.getByText('For Spain.')).toBeVisible();
  await click(page, 'No');
  await click(page, 'Save answer');
  await expect(page.getByRole('button', { name: 'Sponsorship No' })).toBeVisible();
  await page.getByRole('button', { name: 'Gender Optional' }).click();
  await click(page, 'Prefer not to say');
  await expect(page.getByRole('button', { name: 'Gender Decline to answer' })).toBeVisible();
  await expect(page.getByRole('button', { name: /Confirm profile/ })).toBeEnabled();
});

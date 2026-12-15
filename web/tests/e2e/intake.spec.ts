import { expect, test } from '@playwright/test';
import type { Intake } from '../../app/interview/intake-fields';

function thread() {
  const turns: Intake['turns'] = [];
  return (body: { prompt: string; text?: string; message?: string; resume_changes?: string[] } | null, changes: string[]) => {
    if (body) {
      const keys = body.resume_changes ?? changes;
      for (const turn of turns) turn.changes = turn.changes.filter(id => !keys.includes(id));
      turns.push({ prompt: body.prompt, message: body.text ?? body.message ?? '', changes: keys, feedback: '' });
    }
    return turns;
  };
}

test('résumé, multi-field dictation, chip correction and explicit confirmation lead to Finder', async ({ page }) => {
  await page.addInitScript(() => {
    class Recognition {
      onresult!: (event: unknown) => void;
      start() {
        this.onresult({ results: [Object.assign([{ transcript: 'I want hybrid jobs, 20 per week. Send answer.' }], { isFinal: true })] });
      }
      abort() {}
    }
    Object.assign(window, { SpeechRecognition: Recognition });
  });
  const fields = {
    legal_name: { label: 'Legal name', group: 'About you', kind: 'text', options: {} },
    work_modes: { label: 'Work modes', group: 'Location and pay', kind: 'multi', options: { hybrid: 'Hybrid', remote: 'Remote' } },
    picks: { label: 'Jobs to review', group: 'Review pace', kind: 'number', options: {} },
    period: { label: 'Review period', group: 'Review pace', kind: 'choice', options: { week: 'Week' } },
    skip: { label: 'Skip jobs', group: 'Search settings', kind: 'multi', options: { seen: 'Seen' }, reason: 'Avoid duplicates.' },
  };
  const values: Record<string, unknown> = { skip: ['seen'] };
  const history = thread();
  const requests: unknown[] = [];
  await page.route('**/api/profile/import/resume', route => {
    values.legal_name = 'Ada Example';
    return route.fulfill({ json: {} });
  });
  await page.route('**/api/profile/intake', route => {
    const body = route.request().postDataJSON();
    if (body) requests.push(body);
    const updates = body?.text ? { picks: 20, period: 'week', work_modes: ['hybrid'] } : body?.edits ?? {};
    Object.assign(values, updates);
    return route.fulfill({ json: {
      fields, values, issues: {}, optional: [], missing: Object.keys(fields).filter(id => !(id in values)),
      changed: Object.keys(updates), confirmed: !!body?.confirm, turns: history(body, Object.keys(updates)),
    } });
  });
  await page.goto('/interview');
  const conversation = page.getByRole('region', { name: 'Interview conversation' });
  await expect(conversation.getByRole('button', { name: 'Legal name' })).toBeVisible();
  await page.getByLabel('Resume file').setInputFiles({
    name: 'sample.txt', mimeType: 'text/plain', buffer: Buffer.from('Ada Example'),
  });
  await expect(conversation.getByRole('button', { name: /Legal name.*Ada Example/ })).toBeVisible();
  await expect(conversation.getByRole('button', { name: 'Work modes' })).toBeVisible();
  await conversation.getByRole('button', { name: 'Dictate' }).click();
  await conversation.getByRole('button', { name: /Work modes.*Hybrid/ }).click();
  await conversation.getByRole('button', { name: 'Remote', exact: true }).click();
  await conversation.getByRole('button', { name: 'Save answer' }).click();
  await expect(conversation.getByRole('button', { name: /Work modes.*Hybrid, Remote/ })).toBeVisible();
  await page.reload();
  await expect(conversation.getByText('sample.txt')).toBeVisible();
  await expect(conversation.getByText('I want hybrid jobs, 20 per week.')).toBeVisible();
  await expect(conversation.getByText('Work modes updated')).toBeVisible();
  await expect(conversation.getByRole('button', { name: /Work modes.*Hybrid, Remote/ })).toHaveCount(1);
  await conversation.getByText(/Review defaults/).click();
  await expect(conversation.getByText('Avoid duplicates.')).toBeVisible();
  await conversation.getByRole('button', { name: /Confirm profile/ }).click();
  await expect(page).toHaveURL(/\/finder$/);
  expect(requests).toMatchObject([
    { message: 'sample.txt', resume_changes: ['legal_name'] },
    { text: 'I want hybrid jobs, 20 per week.', focus: 'work_modes' },
    { edits: { work_modes: ['hybrid', 'remote'] } },
    { confirm: true },
  ]);
});

test('hands-free dictation waits for the next prompt and stops after spoken confirmation', async ({ page }) => {
  await page.addInitScript(() => {
    const replies = ['100 per week, send answer.', 'Confirm profile, send answer.'];
    class Recognition {
      onresult!: (event: unknown) => void;
      start() {
        this.onresult({ results: [Object.assign([{ transcript: replies.shift() }], { isFinal: true })] });
      }
      abort() {}
    }
    Object.assign(window, { SpeechRecognition: Recognition });
  });
  const requests: unknown[] = [];
  await page.route('**/api/profile/intake', route => {
    const body = route.request().postDataJSON();
    if (body) requests.push(body);
    return route.fulfill({ json: {
      fields: { picks: { group: 'Review pace', label: 'Jobs to review', kind: 'number', options: {} } },
      values: body ? { picks: 100, period: 'week' } : {}, missing: body ? [] : ['picks'],
      issues: {}, optional: [], changed: body ? ['picks'] : [], confirmed: !!body?.confirm,
    } });
  });
  await page.goto('/interview');
  await page.getByLabel('Keep listening between replies').check();
  await page.getByRole('button', { name: 'Dictate' }).click();
  await expect(page).toHaveURL(/\/finder$/);
  expect(requests).toMatchObject([{ text: '100 per week,', focus: 'picks' }, { confirm: true }]);
});

test('the thread keeps earlier prompts and corrections while the mic previews speech before sending', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await page.addInitScript(() => {
    class Recognition {
      onresult!: (event: unknown) => void;
      start() {
        this.onresult({ results: [Object.assign([{ transcript: 'maybe Denver' }], { isFinal: false })] });
      }
      stop() {
        this.onresult({ results: [Object.assign([{ transcript: 'Actually Denver. Stop dictation.' }], { isFinal: true })] });
      }
      abort() {}
    }
    Object.assign(window, { SpeechRecognition: Recognition });
  });
  const fields = {
    city: { label: 'Home city', group: 'About you', kind: 'text', options: {}, description: 'Current city.' },
    picks: { label: 'Jobs to review', group: 'Review pace', kind: 'number', options: {} },
    eeo_race: { label: 'Race', group: 'Voluntary disclosures', kind: 'text', options: {} },
    eeo_gender: { label: 'Gender', group: 'Voluntary disclosures', kind: 'text', options: {} },
  };
  const values: Record<string, unknown> = {};
  const history = thread();
  const requests: unknown[] = [];
  await page.route('**/api/profile/intake', route => {
    const body = route.request().postDataJSON();
    if (body) requests.push(body);
    const updates = body?.edits ?? (body?.focus === 'city' ? { city: 'Denver' } : body?.focus === 'picks' ? { picks: 20 } : {});
    Object.assign(values, updates);
    return route.fulfill({ json: {
      fields, values: { period: 'week', ...values }, issues: {}, optional: ['eeo_race', 'eeo_gender'].filter(id => !(id in values)),
      missing: ['city', 'picks'].filter(id => !(id in values)), changed: Object.keys(updates), confirmed: false,
      turns: history(body, Object.keys(updates)),
    } });
  });
  await page.goto('/interview');
  const input = page.getByLabel('Your answer');
  const log = page.getByRole('log', { name: 'Messages' });
  await page.getByRole('button', { name: 'Dictate' }).click();
  await expect(input).toHaveValue('maybe Denver');
  await page.getByRole('button', { name: 'Stop dictation' }).click();
  await expect(input).toHaveValue('Actually Denver.');
  expect(requests).toHaveLength(0);
  await input.press('Enter');
  await expect(log.getByText(/How many jobs/)).toBeVisible();
  await input.fill('20 per week');
  await input.press('Enter');
  await expect(log.getByText('Where do you live now?')).toBeVisible();
  await expect(log.getByText('Actually Denver.')).toBeVisible();
  await expect(log.getByText('20 per week')).toBeVisible();
  await log.getByRole('button', { name: /Home city Denver/ }).click();
  await page.getByRole('textbox', { name: 'Home city' }).fill('Boulder');
  await page.getByRole('button', { name: 'Save answer' }).click();
  await expect(log.getByRole('button', { name: /Home city Boulder/ })).toHaveCount(1);
  await expect(log.getByRole('button', { name: /Home city Denver/ })).toHaveCount(0);
  await input.fill('Voluntary disclosures');
  await input.press('Enter');
  await expect(log.getByText(/put for race/)).toBeVisible();
  await log.getByRole('button', { name: 'Skip this question' }).click();
  await expect(log.getByText(/put for gender/)).toBeVisible();
  await log.getByRole('button', { name: 'Prefer not to say' }).click();
  await expect(log.getByRole('button', { name: /Gender Decline to answer/ })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Send answer' })).toBeInViewport();
  expect(requests).toHaveLength(5);
  expect(requests.at(-1)).toMatchObject({ edits: { eeo_gender: 'Decline to answer' } });
  await page.reload();
  await expect(log.getByText('Where do you live now?')).toBeVisible();
  await expect(log.getByText('Actually Denver.')).toBeVisible();
  await expect(log.getByRole('button', { name: /Home city Boulder/ })).toHaveCount(1);
  await expect(log.getByRole('paragraph').filter({ hasText: 'You Voluntary disclosures' })).toBeVisible();
});

test('a country reply brings up the new sponsorship question for that opening', async ({ page }) => {
  const group = 'For Sample · Developer';
  const fields = {
    form_country: { label: 'Work country', description: 'Where will you work?', group, kind: 'text', options: {} },
    form_sponsor: { label: 'Will you require sponsorship?', description: 'For Spain.', group, kind: 'text', options: {} },
  };
  await page.route('**/api/profile/intake', route => {
    const answered = !!route.request().postDataJSON()?.text;
    return route.fulfill({ json: {
      fields: answered ? fields : { form_country: fields.form_country },
      values: answered ? { form_country: 'Spain' } : {}, issues: {}, missing: [],
      optional: [answered ? 'form_sponsor' : 'form_country'], changed: answered ? ['form_country'] : [],
    } });
  });
  await page.goto('/interview');
  const input = page.getByLabel('Your answer');
  await input.fill('For Sample Developer');
  await input.press('Enter');
  await expect(page.getByText(/Where will you work/)).toBeVisible();
  await input.fill('Spain');
  await input.press('Enter');
  await expect(page.getByText(/Will you require sponsorship\? For Spain/)).toBeVisible();
});

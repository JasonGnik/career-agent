import { expect, test, type Page } from '@playwright/test';

async function setup(page: Page, locations = '') {
  const questions = [
    ['legal_name', 'Legal name', 'text'], ['email', 'Email', 'email'], ['phone', 'Phone', 'phone'],
    ['city', 'City', 'text'], ['target_roles', 'Target roles', 'list'], ['locations', 'Locations', 'list'],
    ['workplace_types', 'Workplace', 'list'], ['salary_floor', 'Salary floor', 'salary'], ['work_authorization', 'Authorized?', 'yes_no'],
    ['sponsorship', 'Require sponsorship?', 'yes_no'], ['start_date', 'Start date', 'date'],
    ['daily_apply_cap', 'Daily limit', 'number'], ['autonomy_level', 'When to apply?', 'select'],
  ].map(([id, question, type]) => ({ id, question, type, answer: id === 'locations' ? locations : '', fact_id: '' }));
  let policy = { daily_apply_cap: 10, autonomy_level: 'approve_every' };
  const documents: string[] = [];
  const writes: string[] = [];
  const payloads: unknown[] = [];
  await page.route('**/api/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname.slice(5);
    if (request.method() !== 'GET') writes.push(request.method() + ' ' + path);
    if (request.postData() && !path.startsWith('profile/import/')) payloads.push(request.postDataJSON());
    if (path === 'profile/onboarding') {
      for (const field of questions) {
        if (field.id in policy) field.answer = String(policy[field.id as keyof typeof policy]);
      }
      return route.fulfill({ json: { questions, documents, policy, timezone: 'America/Chicago', submit_enabled: false, threshold: 80 } });
    }
    if (path.startsWith('profile/import/')) {
      expect(request.headers()['content-type']).toContain('multipart/form-data');
      documents.push(path.split('/').at(-1)!);
      questions[0].answer = 'Ada Example';
      Object.assign(questions[1], { answer: 'user@example.test', fact_id: 'email-id' });
    } else if (path === 'profile/autonomy') {
      policy = request.postDataJSON();
    } else if (path === 'profile/onboarding/answers' || path === 'profile/facts/email-id') {
      const { question_id, answer } = request.postDataJSON();
      const field = questions.find(q => q.id === (question_id ?? 'email'))!;
      field.answer = answer;
    } else return route.abort();
    return route.fulfill({ json: {} });
  });
  await page.goto('/interview');
  return { writes, payloads };
}

test('résumé prefill, quick choices and threshold policy save the profile without retyping', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-01-31T18:00:00Z'));
  const { writes, payloads } = await setup(page);
  const click = (name: string) => page.getByRole('button', { name, exact: true }).click();
  await expect(page.getByText(/STAR story/)).toHaveCount(0);
  await page.getByLabel('Resume file').setInputFiles({
    name: 'sample.txt', mimeType: 'text/plain', buffer: Buffer.from('Ada Example\nuser@example.test'),
  });
  await expect(page.getByRole('status')).toContainText('Imported sample.txt');
  await click('Continue');
  await expect(page.getByText('Ada Example')).toBeVisible();
  await expect(page.getByText('user@example.test')).toBeVisible();
  await click('Edit Email');
  await page.getByLabel('Email', { exact: true }).fill('edited@example.test');
  await click('Save and continue');
  await click('QA Engineer');
  await click('Software Engineer');
  await click('QA Engineer');
  await click('Chicago, IL');
  await click('Seattle, WA');
  await click('Remote');
  await click('Hybrid');
  await click('$100k');
  await click('Save and continue');
  await page.getByRole('group', { name: 'Authorized?' }).getByRole('button', { name: 'Yes' }).click();
  await page.getByRole('group', { name: 'Require sponsorship?' }).getByRole('button', { name: 'No' }).click();
  await click('1 month');
  await click('Save and continue');
  await expect(page.getByRole('radio', { name: /Approve every/ })).toBeChecked();
  await expect(page.getByText(/Draft only/)).toBeVisible();
  await click('20');
  await page.getByText('Auto-apply above a threshold').click();
  await page.getByRole('button', { name: /Save and open/ }).click();
  await expect(page).toHaveURL(/\/apply$/);
  expect(writes.slice(0, 2)).toEqual(['POST profile/import/resume', 'PATCH profile/facts/email-id']);
  expect(payloads).toEqual([
    { answer: 'edited@example.test' },
    { question_id: 'target_roles', answer: 'Software Engineer' },
    { question_id: 'locations', answer: 'Chicago, IL; Seattle, WA' },
    { question_id: 'workplace_types', answer: 'Remote; Hybrid' },
    { question_id: 'salary_floor', answer: '100000' },
    { question_id: 'work_authorization', answer: 'yes' },
    { question_id: 'sponsorship', answer: 'no' },
    { question_id: 'start_date', answer: '2026-02-28' },
    { daily_apply_cap: 20, autonomy_level: 'auto_threshold' },
  ]);
  await page.goto('/interview#automation');
  await expect(page.getByRole('button', { name: '20', pressed: true })).toBeVisible();
  await expect(page.getByRole('radio', { name: /above a threshold/ })).toBeChecked();
  await page.getByRole('button', { name: /Contact details/ }).click();
  await expect(page.getByText('edited@example.test')).toBeVisible();
});

test('custom choices and ready-card policy save and reopen', async ({ page }) => {
  const { payloads } = await setup(page);
  await page.getByRole('button', { name: /Job preferences/ }).click();
  await page.getByRole('button', { name: /Other role/ }).click();
  await page.getByLabel('Other role').fill('Test Lead');
  await page.getByLabel('Other role').press('Enter');
  await expect(page.getByRole('button', { name: 'Test Lead', pressed: true })).toBeVisible();
  await page.getByRole('button', { name: 'Custom' }).click();
  await page.getByLabel('Salary floor').fill('95000');
  await page.getByRole('button', { name: 'Save and continue' }).click();
  await page.getByRole('button', { name: /Skip this step/ }).click();
  await page.getByRole('button', { name: 'Custom' }).click();
  await page.getByLabel('Daily limit').fill('4');
  await page.getByRole('radio', { name: /Auto-apply to ready/ }).check();
  await page.getByRole('button', { name: /Save and open/ }).click();
  await expect(page).toHaveURL(/\/apply$/);
  expect(payloads).toEqual([
    { question_id: 'target_roles', answer: 'Test Lead' },
    { question_id: 'salary_floor', answer: '95000' },
    { daily_apply_cap: 4, autonomy_level: 'auto_ready' },
  ]);
  await page.goto('/interview#automation');
  await expect(page.getByLabel('Daily limit')).toHaveValue('4');
  await expect(page.getByRole('radio', { name: /Auto-apply to ready/ })).toBeChecked();
});

test('earlier Remote locations keep workplace preferences when cities change', async ({ page }) => {
  const { payloads } = await setup(page, 'Chicago, IL; Remote');
  const preferences = page.getByRole('button', { name: /Job preferences/ });
  const next = page.getByRole('button', { name: 'Save and continue' });
  await preferences.click();
  await expect(page.getByRole('button', { name: 'Remote', pressed: true })).toBeVisible();
  await next.click();
  await expect(page).toHaveURL(/#eligibility$/);
  expect(payloads).toEqual([]);
  await preferences.click();
  await page.getByRole('button', { name: 'Seattle, WA' }).click();
  await next.click();
  await expect(page).toHaveURL(/#eligibility$/);
  expect(payloads).toEqual([
    { question_id: 'locations', answer: 'Chicago, IL; Seattle, WA' },
    { question_id: 'workplace_types', answer: 'Remote; Hybrid; Onsite' },
  ]);
});

test('every first-run step can be skipped without writes', async ({ page }) => {
  const { writes } = await setup(page);
  for (let index = 0; index < 5; index++) await page.getByRole('button', { name: 'Skip this step' }).click();
  await expect(page).toHaveURL(/\/apply$/);
  expect(writes).toEqual([]);
});

test('LinkedIn import is optional and failed uploads can be retried', async ({ page }) => {
  const { writes } = await setup(page);
  await page.route('**/api/profile/import/linkedin', route =>
    route.fulfill({ status: 422, json: { detail: 'Choose a readable PDF.' } }), { times: 1 });
  const upload = page.getByLabel('LinkedIn PDF file');
  const file = { name: 'linkedin.pdf', mimeType: 'application/pdf', buffer: Buffer.from('fixture') };
  await upload.setInputFiles(file);
  await expect(page.getByRole('main').getByRole('alert')).toContainText('Choose a readable PDF.');
  await upload.setInputFiles(file);
  await expect(page.getByRole('status')).toContainText('Imported linkedin.pdf');
  expect(writes).toEqual(['POST profile/import/linkedin']);
});

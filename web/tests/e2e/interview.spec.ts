import { expect, test, type Page } from '@playwright/test';

async function setup(page: Page) {
  const questions = [
    ['legal_name', 'Legal name', 'text'], ['email', 'Email', 'email'], ['phone', 'Phone', 'phone'],
    ['city', 'City', 'text'], ['target_roles', 'Target roles', 'list'], ['locations', 'Locations', 'list'],
    ['salary_floor', 'Salary floor', 'salary'], ['work_authorization', 'Authorized?', 'yes_no'],
    ['sponsorship', 'Require sponsorship?', 'yes_no'], ['start_date', 'Start date', 'date'],
    ['daily_apply_cap', 'Daily limit', 'number'], ['autonomy_level', 'When to apply?', 'select'],
  ].map(([id, question, type]) => ({ id, question, type, answer: '', fact_id: '' }));
  let policy = { daily_apply_cap: 10, autonomy_level: 'approve_every' };
  const documents: string[] = [];
  const writes: string[] = [];
  await page.route('**/api/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname.slice(5);
    if (request.method() !== 'GET') writes.push(request.method() + ' ' + path);
    if (path === 'profile/onboarding') {
      for (const field of questions) {
        if (field.id in policy) field.answer = String(policy[field.id as keyof typeof policy]);
      }
      return route.fulfill({ json: { questions, documents, policy, timezone: 'America/Chicago', submit_enabled: false } });
    }
    if (path.startsWith('profile/import/')) {
      expect(request.headers()['content-type']).toContain('multipart/form-data');
      documents.push(path.split('/').at(-1)!);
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
  return writes;
}

test('import, correct a saved fact, skip fields and choose automatic review', async ({ page }) => {
  const writes = await setup(page);
  await expect(page.getByText(/STAR story/)).toHaveCount(0);
  await page.getByLabel('Resume file').setInputFiles({
    name: 'sample.txt', mimeType: 'text/plain', buffer: Buffer.from('Sample Co\nProduct designer\nuser@example.test'),
  });
  await expect(page.getByRole('status')).toContainText('Imported sample.txt');
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
  await expect(page.getByLabel('Email')).toHaveValue('user@example.test');
  await page.getByLabel('Email').fill('edited@example.test');
  await page.getByLabel('Legal name').fill('Ada Example');
  const next = page.getByRole('button', { name: 'Save and continue' });
  await next.click();
  await page.getByLabel('Target roles').fill('QA Engineer');
  await next.click();
  await page.getByLabel('Require sponsorship?').selectOption('no');
  await next.click();
  await expect(page.getByRole('radio', { name: /Ask me/ })).toBeChecked();
  await expect(page.getByText(/Draft only/)).toBeVisible();
  await page.getByLabel('Daily limit').fill('4');
  await page.getByRole('radio', { name: /Apply to ready/ }).check();
  await page.getByRole('button', { name: /Save and open/ }).click();
  await expect(page).toHaveURL(/\/apply$/);
  expect(writes).toEqual(['POST profile/import/resume', 'POST profile/onboarding/answers', 'PATCH profile/facts/email-id',
    'POST profile/onboarding/answers', 'POST profile/onboarding/answers', 'PUT profile/autonomy']);
  await page.goto('/interview#automation');
  await expect(page.getByLabel('Daily limit')).toHaveValue('4');
  await expect(page.getByRole('radio', { name: /Apply to ready/ })).toBeChecked();
  await page.getByRole('button', { name: /Contact details/ }).click();
  await expect(page.getByLabel('Email')).toHaveValue('edited@example.test');
});

test('every first-run step can be skipped without writes', async ({ page }) => {
  const writes = await setup(page);
  for (let index = 0; index < 5; index++) await page.getByRole('button', { name: 'Skip this step' }).click();
  await expect(page).toHaveURL(/\/apply$/);
  expect(writes).toEqual([]);
});

test('LinkedIn import is optional and failed uploads can be retried', async ({ page }) => {
  const writes = await setup(page);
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

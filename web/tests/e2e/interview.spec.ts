import path from 'node:path';
import { expect, test } from '@playwright/test';
import type { InterviewQuestion } from '../../app/types';

const travel: InterviewQuestion = {
  id: 'criteria.travel_limit', category: 'criteria', needs_clarification: false,
  prompt: 'What is the maximum travel percentage you would accept, for example 20%?',
};
const roles: InterviewQuestion = {
  id: 'criteria.target_roles', category: 'criteria', needs_clarification: false,
  prompt: 'Which roles are you looking for? List titles separated by semicolons.',
};

test('a saved answer survives a failed question refresh and completion opens review', async ({ page }) => {
  let saved = false;
  let recovered = false;
  const answers: unknown[] = [];
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/profile/interview/next?limit=100', route => {
    if (saved && !recovered) {
      recovered = true;
      return route.fulfill({ status: 503, json: { detail: 'Please try again.' } });
    }
    return route.fulfill({ json: saved ? [] : [travel] });
  });
  await page.route('**/api/profile/interview/answers', route => {
    expect(route.request().method()).toBe('POST');
    answers.push(route.request().postDataJSON());
    saved = true;
    return route.fulfill({ json: {
      id: 'travel-answer', scope: 'local-candidate', category: 'criteria', key: travel.id,
      source_kind: 'interview', source_ref: travel.id, value: 25, quote: '25%', confidence: 1,
      status: 'active', created_at: '2026-11-10T13:00:00Z', updated_at: '2026-11-10T13:00:00Z',
    } });
  });

  await page.goto('/interview');
  await expect(page.getByRole('progressbar')).toHaveAttribute('aria-valuetext', 'Question 1 of 1 in this session');
  await page.getByRole('textbox', { name: 'Your answer' }).fill('25%');
  await page.getByRole('textbox', { name: 'Your answer' }).press('Enter');
  await expect(page.getByRole('main').getByRole('alert')).toContainText('Could not load your next question');
  await expect(page.getByRole('log')).toContainText('25%');
  await page.getByRole('button', { name: 'Try again' }).click();
  await expect(page).toHaveURL(/\/review$/);
  expect(answers).toEqual([{ question_id: travel.id, answer: '25%' }]);
});

for (const kind of ['resume', 'linkedin'] as const) {
  test(`import a ${kind} file and continue with the updated prompt`, async ({ page }) => {
    let imported = false;
    const filename = kind === 'resume' ? 'sample.txt' : 'linkedin.pdf';
    await page.route('**/api/**', route => route.abort());
    await page.route('**/api/profile/interview/next?limit=100', route =>
      route.fulfill({ json: imported ? [travel] : [roles, travel] }));
    await page.route(`**/api/profile/import/${kind}`, route => {
      expect(route.request().method()).toBe('POST');
      expect(route.request().headers()['content-type']).toMatch(/^multipart\/form-data; boundary=/);
      expect(route.request().postDataBuffer()?.toString('latin1')).toContain(`name="file"; filename="${filename}"`);
      imported = true;
      return route.fulfill({ json: { id: '1'.repeat(64), characters: 60, autofilled_fields: [] } });
    });

    await page.goto('/interview');
    await page.getByRole('button', { name: 'Import a document' }).click();
    const dialog = page.getByRole('dialog', { name: 'Import a document' });
    if (kind === 'resume') {
      await dialog.getByLabel('Resume file').setInputFiles({
        name: filename, mimeType: 'text/plain', buffer: Buffer.from('Sample Co\nProduct designer\nDesigned the customer onboarding flow.'),
      });
    } else {
      await dialog.getByLabel('LinkedIn PDF file').setInputFiles(
        path.resolve('../backend/tests/fixtures/profile/linkedin.pdf'));
    }
    await expect(dialog).not.toBeVisible();
    await expect(page.getByRole('log')).toContainText(travel.prompt);
    await expect(page.getByRole('status')).toHaveText(`Imported ${filename}.`);
    await expect(page.getByRole('log')).not.toContainText(roles.prompt);
  });
}

import { expect, test, type Page } from '@playwright/test';
import type { Intake } from '../../app/interview/intake-fields';

const sample = { name: 'sample.txt', mimeType: 'text/plain', buffer: Buffer.from('Sample Candidate') };
const contact = { label: 'Legal name', group: 'About you', description: '', kind: 'text', options: {} } as const;
const years = { ...contact, group: 'Experience', kind: 'number', min: 0, max: 50, step: 1 } as const;
const click = (page: Page, name: string) => page.getByRole('button', { name, exact: true }).click();
const opener = { prompt: 'What roles are you going after?', keys: ['target_roles'], round: 1, index: 1, total: 2 };
const disclosure = { ...opener, prompt: 'Any optional disclosures?', keys: ['eeo_gender'], index: 2 };
const followUp = { ...opener, prompt: 'What city do you live in?', keys: ['city'], round: 2, total: 1 };

async function setup(page: Page) {
  const draft: Intake = {
    fields: {
      legal_name: contact, 'years.experience': { ...years, label: 'Years of experience' },
      'years.stretch': { ...years, label: 'Extra years' }, city: { ...contact, label: 'Home city' },
      target_roles: { ...contact, group: 'Roles', kind: 'list', label: 'Target titles' },
      adjacent_roles: { ...contact, group: 'Roles', kind: 'list', label: 'Suggested adjacent titles' },
      eeo_gender: { ...contact, group: 'Voluntary disclosures', label: 'Gender' },
      cover_letters: { ...contact, group: 'Cover letter', label: 'Include a cover letter', kind: 'boolean' },
      cover_letter_voice: { ...contact, group: 'Cover letter', label: 'Writing style' },
    },
    missing: ['legal_name', 'years.experience', 'years.stretch', 'city', 'target_roles'],
    values: {}, optional: ['eeo_gender'], issues: {}, skipped: [], answers: [], confirmed: false,
    model: 'sample-model', cost_usd: 0, question: opener,
  };
  const posts: unknown[] = [];
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/profile/intake/resume', route => {
    expect(route.request().headers()['content-type']).toContain('multipart/form-data');
    expect(route.request().postDataBuffer()?.toString()).toContain('Sample Candidate');
    draft.values.legal_name = 'Sample Candidate';
    draft.resume_fields = ['legal_name'];
    draft.resume_name = sample.name;
    draft.missing.shift();
    return route.fulfill({ json: draft });
  });
  await page.route('**/api/profile/intake', route => {
    if (route.request().method() === 'POST') {
      const body = route.request().postDataJSON();
      posts.push(body);
      if (body.back) {
        draft.answers.pop();
        draft.question = opener;
      } else if (body.answer) {
        draft.answers.push({ ...draft.question!, text: body.answer });
        if (draft.question === opener) draft.question = disclosure;
        else if (draft.question === disclosure) {
          Object.assign(draft.values, {
            target_roles: ['Welder', 'Fabricator'], adjacent_roles: ['Pipe welder', 'Metal fitter'],
            'years.experience': 2, 'years.stretch': 3, cover_letters: true, cover_letter_voice: 'Concise',
          });
          draft.question = followUp;
          draft.skipped.push('eeo_gender');
          draft.cost_usd = .01234;
        } else {
          draft.values.city = body.answer;
          draft.question = null;
          draft.cost_usd = .01927;
        }
      }
      Object.assign(draft.values, body.edits);
      draft.missing = draft.missing.filter(key => !(key in draft.values));
      draft.skipped = draft.skipped.filter(key => !(key in draft.values));
      draft.confirmed = !!body.confirm;
    }
    return route.fulfill({ json: draft });
  });
  return { draft, posts };
}

test('manual entry works without a provider and retains edits to uploaded résumé facts', async ({ page }) => {
  const { draft, posts } = await setup(page);
  draft.model = null;
  await page.goto('/interview');
  await expect(page.getByRole('link', { name: /set up a model/ })).toHaveAttribute('href', '/settings');
  await page.getByLabel('Resume file').setInputFiles(sample);
  await expect(page.getByText(sample.name)).toBeVisible();
  await page.getByRole('link', { name: 'Skip to manual' }).click();
  await expect(page).toHaveURL(/#review$/);
  for (const field of Object.values(draft.fields)) {
    await expect(page.getByRole('button', { name: new RegExp(field.label) })).toBeEnabled();
  }
  await expect(page.getByRole('button', { name: /Confirm profile/ })).toBeDisabled();
  await page.getByRole('button', { name: /Legal name Sample Candidate From résumé/ }).click();
  await page.getByLabel('Legal name', { exact: true }).fill('Sample Applicant');
  await click(page, 'Save answer');
  await expect(page.getByRole('button', { name: /Legal name Sample Applicant/ })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button', { name: /Legal name Sample Applicant/ })).toBeVisible();
  expect(posts).toEqual([{ edits: { legal_name: 'Sample Applicant' } }]);
});

test('paste, revise, resume, skip optional disclosures, follow up and confirm an edited profile', async ({ page }) => {
  const { posts } = await setup(page);
  await page.goto('/interview');
  await expect(page.getByRole('heading', { name: opener.prompt })).toBeVisible();
  await expect(page.getByRole('textbox')).toHaveCount(1);
  const answer = page.getByRole('textbox', { name: opener.prompt });
  await answer.fill('Welder');
  await click(page, 'Paste résumé');
  await page.getByLabel('Résumé text').fill('Sample Candidate');
  await click(page, 'Use résumé');
  await expect(page.getByText(sample.name)).toBeVisible();
  await expect(answer).toHaveValue('Welder');
  await click(page, 'Next');
  await expect(page.getByRole('heading', { name: disclosure.prompt })).toBeVisible();
  await click(page, 'Back');
  await expect(answer).toHaveValue('Welder');
  await answer.fill('Welder and fabricator');
  await answer.press('Control+Enter');
  await expect(page.getByRole('heading', { name: disclosure.prompt })).toBeVisible();
  await page.reload();
  await click(page, 'Skip question');
  await expect(page.getByText('Follow-up 1 of 1')).toBeVisible();
  await expect(page.getByText('Interview cost · $0.01234')).toBeVisible();
  await page.getByRole('textbox', { name: followUp.prompt }).fill('Chicago');
  await click(page, 'Check my answers');
  await expect(page).toHaveURL(/#review$/);
  await expect(page.getByText('Interview cost · $0.01927')).toBeVisible();
  await expect(page.getByText('Welder, Fabricator')).toBeVisible();
  await expect(page.getByText(/Include jobs asking for up to 5 years/)).toBeVisible();
  await page.getByRole('button', { name: /Suggested adjacent titles/ }).click();
  await expect(page.getByRole('button', { name: 'Pipe welder', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await click(page, 'Pipe welder');
  await expect(page.getByRole('textbox', { name: 'Suggested adjacent titles' })).toHaveValue('Metal fitter');
  await click(page, 'Save answer');
  await expect(page.getByRole('button', { name: /Suggested adjacent titles Metal fitter/ })).toBeVisible();
  await page.getByRole('button', { name: /Suggested adjacent titles/ }).click();
  await click(page, 'Metal fitter');
  await click(page, 'Save answer');
  await expect(page.getByRole('button', { name: /Suggested adjacent titles None/ })).toBeVisible();
  await page.getByLabel('Jump to section').selectOption({ label: 'Cover letter' });
  await expect(page.locator('section').filter({ hasText: 'Include a cover letter' })).toBeFocused();
  await page.getByRole('button', { name: /Include a cover letter Yes/ }).click();
  await click(page, 'No');
  await click(page, 'Save answer');
  await expect(page.getByText('Writing style')).toBeVisible();
  await page.getByRole('button', { name: /Skipped 1/ }).click();
  await expect(page.getByRole('button', { name: /Gender Optional Skipped/ })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button', { name: /Include a cover letter No/ })).toBeVisible();
  await page.getByRole('button', { name: /Confirm profile/ }).click();
  await expect(page).toHaveURL(/\/apply$/);
  expect(posts).toEqual([
    { answer: 'Welder' }, { back: true }, { answer: 'Welder and fabricator' }, { answer: 'skip' },
    { answer: 'Chicago' }, { edits: { adjacent_roles: ['Metal fitter'] } }, { edits: { adjacent_roles: [] } },
    { edits: { cover_letters: false } }, { confirm: true },
  ]);
});

test('recoverable upload and model errors preserve the answer on mobile', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  const { draft } = await setup(page);
  draft.question = followUp;
  await page.route('**/api/profile/intake/resume', route =>
    route.fulfill({ status: 422, json: { detail: 'File is unreadable.' } }));
  await page.goto('/interview');
  await page.getByLabel('Resume file').setInputFiles(sample);
  await expect(page.getByRole('main').getByRole('alert')).toHaveText('File is unreadable.');
  await page.route('**/api/profile/intake', route =>
    route.fulfill({ status: 422, json: { detail: 'Model unavailable. Try again.' } }), { times: 1 });
  const input = page.getByRole('textbox');
  await input.fill('Chicago');
  await click(page, 'Check my answers');
  await expect(page.getByRole('main').getByRole('alert')).toHaveText('Model unavailable. Try again.');
  await expect(input).toHaveValue('Chicago');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(360);
  await click(page, 'Check my answers');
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

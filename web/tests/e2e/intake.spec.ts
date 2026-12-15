import { expect, test, type Page } from '@playwright/test';
import type { Intake } from '../../app/interview/intake-fields';

const sample = { name: 'sample.txt', mimeType: 'text/plain', buffer: Buffer.from('Sample Candidate') };
const contact = { label: 'Legal name', group: 'About you', description: '', kind: 'text', options: {} } as const;
const years = { ...contact, group: 'Experience', kind: 'number', min: 0, max: 50, step: 1 } as const;
const click = (page: Page, name: string) => page.getByRole('button', { name, exact: true }).click();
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
    model: 'sample-model', cost_usd: 0, question: null,
  };
  const posts: unknown[] = [];
  await page.route('**/api/**', route => route.abort());
  await page.route('**/api/profile/intake/resume*', route => {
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
      if (body.tap_step) draft.tap_step = body.tap_step;
      if (body.include_adjacent != null) draft.include_adjacent = body.include_adjacent;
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
  await expect(page.getByText(/read your résumé locally/)).toBeVisible();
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

test('paste a résumé, select roles, go back, resume, decline disclosure and confirm', async ({ page }) => {
  const { draft, posts } = await setup(page);
  draft.fields = Object.fromEntries(['target_roles', 'adjacent_roles', 'eeo_gender', 'cover_letters']
    .map(id => [id, draft.fields[id]]));
  draft.missing = ['target_roles'];
  draft.values = { cover_letters: true, adjacent_roles: [] };
  draft.cover_template = 'Dear {company}, I am applying for {role}. {why_team}';
  await page.goto('/interview');
  await click(page, 'Paste résumé');
  await page.getByLabel('Résumé text').fill('Sample Candidate');
  await click(page, 'Use résumé');
  await expect(page.getByText(sample.name)).toBeVisible();
  await click(page, 'Next');
  const title = page.getByRole('textbox', { name: 'Job title' });
  await title.fill('Welder');
  await title.press('Enter');
  await click(page, 'Fabricator');
  await click(page, 'Exact only');
  await click(page, 'Next');
  await expect(page.getByText('{Why this team}')).toBeVisible();
  expect(draft.values.target_roles).toEqual(['Welder']);
  expect(draft.values.adjacent_roles).toEqual([]);
  await click(page, 'Back');
  await expect(page.getByRole('button', { name: 'Exact only' })).toHaveAttribute('aria-pressed', 'true');
  await click(page, 'Include adjacent');
  await click(page, 'Fabricator');
  await click(page, 'Next');
  await click(page, 'Show next sample job');
  await expect(page.getByText('Canopy', { exact: true })).toBeVisible();
  await click(page, 'No cover letters');
  await click(page, 'Next');
  await expect(page.getByRole('heading', { name: /your gender/ })).toBeVisible();
  await page.reload();
  await click(page, 'Female');
  await click(page, 'Female');
  await expect(page.getByRole('button', { name: 'Female', exact: true })).toHaveAttribute('aria-pressed', 'false');
  await click(page, 'Prefer not to say');
  await click(page, 'Review profile');
  await expect(page.getByText('Decline to answer')).toBeVisible();
  await expect(page.getByRole('button', { name: /Include a cover letter No/ })).toBeVisible();
  await page.getByRole('button', { name: /Suggested adjacent titles/ }).click();
  await click(page, 'Fabricator');
  await click(page, 'Save answer');
  await expect(page.getByRole('button', { name: /Suggested adjacent titles None/ })).toBeVisible();
  await page.reload();
  await page.getByRole('button', { name: /Confirm profile/ }).click();
  await expect(page).toHaveURL(/\/apply$/);
  expect(posts.at(-1)).toEqual({ confirm: true });
});

test('recoverable upload and save errors preserve the answer on mobile', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  const { draft } = await setup(page);
  await page.route('**/api/profile/intake/resume*', route =>
    route.fulfill({ status: 422, json: { detail: 'File is unreadable.' } }));
  await page.goto('/interview');
  await page.getByLabel('Resume file').setInputFiles(sample);
  await expect(page.getByRole('main').getByRole('alert')).toHaveText('File is unreadable.');
  await click(page, 'Next');
  const input = page.getByLabel('Job title');
  await input.fill('Welder');
  await page.route('**/api/profile/intake', route =>
    route.fulfill({ status: 422, json: { detail: 'Save failed. Try again.' } }), { times: 1 });
  await click(page, 'Next');
  await expect(page.getByRole('main').getByRole('alert')).toHaveText('Save failed. Try again.');
  await expect(input).toHaveValue('Welder');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(360);
  await click(page, 'Next');
  await expect.poll(() => draft.values.target_roles).toEqual(['Welder']);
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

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
    model: 'sample-model', question: null,
  };
  const posts: unknown[] = [];
  await page.route('**/api/**', route => route.abort());
  const policy = { mode: 'legacy', optional: false, text: '', has_pdf: false };
  await page.route('**/api/apply-deck/letter-policy', route => {
    if (route.request().method() === 'PUT') Object.assign(policy, route.request().postDataJSON());
    return route.fulfill({ json: policy });
  });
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
  return { draft, posts, policy };
}

test('manual entry works without a provider and retains edits to uploaded résumé facts', async ({ page }) => {
  const { draft, posts } = await setup(page);
  draft.model = null;
  await page.goto('/interview');
  await expect(page.getByText(/read your résumé locally/)).toBeVisible();
  await page.getByLabel('Resume file').setInputFiles(sample);
  await expect(page.getByText(sample.name)).toBeVisible();
  await page.getByRole('link', { name: 'View profile' }).click();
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
  await expect(page).toHaveURL(/\/finder\?view=applications$/);
  expect(posts.at(-1)).toEqual({ confirm: true });
});

test('typed role matches and custom titles stay in the exact targets', async ({ page }) => {
  const { draft } = await setup(page);
  draft.tap_step = 'target_roles';
  await page.goto('/interview');
  const title = page.getByRole('textbox', { name: 'Job title' });
  await title.fill('pm');
  await click(page, 'Project Manager');
  await expect(title).toHaveValue('');
  await title.fill('csm');
  await title.press('Enter');
  await title.fill('Orchard Archivist');
  await click(page, 'Add');
  await click(page, 'Exact only');
  await click(page, 'Next');
  await expect.poll(() => draft.values.target_roles).toEqual(['Project Manager', 'Customer Success Manager', 'Orchard Archivist']);
  expect(draft.values.adjacent_roles).toEqual([]);
});

test('editing a role completes only the active line in either profile list', async ({ page }) => {
  const { draft } = await setup(page);
  await page.goto('/interview#review');
  await page.getByRole('button', { name: /Target titles/ }).click();
  const targets = page.getByRole('textbox', { name: 'Target titles' });
  await targets.fill('Director, Events\n\nOrchard Archivist');
  await targets.press('Control+Home');
  await targets.press('ArrowDown');
  await targets.pressSequentially('proj');
  await targets.press('Control+End');
  await expect(page.getByRole('group', { name: 'Role suggestions' })).toHaveCount(0);
  await targets.press('ArrowUp');
  await click(page, 'Project Manager');
  await click(page, 'Save answer');
  await expect.poll(() => draft.values.target_roles).toEqual(['Director, Events', 'Project Manager', 'Orchard Archivist']);
  await page.getByRole('button', { name: /Suggested adjacent titles/ }).click();
  const adjacent = page.getByRole('textbox', { name: 'Suggested adjacent titles' });
  await adjacent.fill('pm');
  await expect(page.getByRole('button', { name: 'Project Manager', exact: true })).toHaveCount(0);
  await adjacent.fill('fde');
  await click(page, 'Forward Deployed Engineer');
  await click(page, 'Save answer');
  await expect.poll(() => draft.values.adjacent_roles).toEqual(['Forward Deployed Engineer']);
});

test('a weekly pace above 50 can be adjusted one job at a time on mobile', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  const { draft } = await setup(page);
  draft.fields.picks = { ...years, label: 'Jobs to review', min: 1, max: 1000 };
  draft.tap_step = 'picks';
  draft.values = { picks: 140, period: 'week' };
  await page.goto('/interview');
  const slider = page.getByRole('slider', { name: 'Jobs to review' });
  await expect(slider).toHaveAttribute('aria-valuenow', '140');
  await slider.press('End');
  await expect(slider).toHaveAttribute('aria-valuenow', '1000');
  await expect(page.getByRole('button', { name: 'One more job' })).toBeDisabled();
  await click(page, 'One fewer job');
  await click(page, 'Next');
  await expect.poll(() => draft.values.picks).toBe(999);
  await click(page, 'Back');
  await expect(slider).toHaveAttribute('aria-valuenow', '999');
  await expect(page.getByRole('button', { name: 'Per week' })).toHaveAttribute('aria-pressed', 'true');
});

test('one click saves a single choice and opens the applicable follow-up', async ({page}) => {
  const {draft, posts} = await setup(page);
  draft.fields['work_authorization.status'] = {...contact, kind:'choice', options:{work_visa_holder:'Work visa holder', us_citizen:'US citizen'}};
  draft.fields.authorized = {...contact, kind:'boolean'};
  draft.fields['work_authorization.needs_sponsorship'] = {...contact, kind:'boolean'};
  draft.tap_step = 'work_authorization.status';
  await page.goto('/interview');
  await expect(page.getByRole('button', {name:'Next', exact:true})).toHaveCount(0);
  await click(page, 'Work visa holder');
  await expect(page.getByRole('heading', {name:'Are you authorized to work in the US today?'})).toBeVisible();
  expect(posts).toEqual([{edits:{'work_authorization.status':'work_visa_holder', authorized:null}, tap_step:'authorized'}]);
  await click(page, 'Yes');
  await expect(page.getByRole('heading', {name:'Will you need visa sponsorship now or later?'})).toBeVisible();
  await page.reload();
  await click(page, 'Back');
  await expect(page.getByRole('button', {name:'Yes', exact:true})).toHaveAttribute('aria-pressed','true');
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

test('profile combines skipped and required fields without employer prompts or costs', async ({ page }) => {
  const { draft } = await setup(page);
  draft.fields = {
    form_country: { ...contact, group: 'For Sample · Developer', label: 'Work country' },
    application_story: { ...contact, label: 'Application example' },
    city: { ...contact, label: 'Home city' },
    eeo_gender: { ...contact, group: 'Voluntary disclosures', label: 'Gender' },
  };
  draft.missing = ['city'];
  draft.skipped = ['form_country', 'eeo_gender', 'city'];
  await page.goto('/interview');
  await expect(page.getByText(/Interview cost/)).toHaveCount(0);
  await page.getByRole('link', { name: 'View profile' }).click();
  await expect(page.getByRole('heading', { name: 'Work examples' })).toBeVisible();
  await expect(page.getByText('Work country')).toHaveCount(0);
  await expect(page.getByRole('combobox', { name: 'Jump to section' })).not.toContainText('For Sample');
  await expect(page.getByText(/Interview cost|Skipped/)).toHaveCount(0);
  await click(page, 'Unanswered 2');
  await expect(page.getByText('Application example')).toHaveCount(0);
  await page.getByRole('button', { name: /Home city/ }).click();
  const city = page.getByRole('textbox', { name: 'Home city' });
  await city.fill('?');
  await page.route('**/api/profile/intake', route =>
    route.fulfill({ status: 422, json: { detail: 'Please specify a city.' } }), { times: 1 });
  await click(page, 'Save answer');
  await expect(page.getByRole('dialog').getByRole('alert')).toHaveText('Please specify a city.');
  await expect(city).toHaveValue('?');
  await city.fill('Chicago');
  await click(page, 'Save answer');
  await expect(page.getByRole('button', { name: 'Unanswered 1' })).toBeVisible();
  await click(page, 'Gender Optional');
  await click(page, 'Prefer not to say');
  await expect(page.getByRole('button', { name: 'Gender Decline to answer' })).toBeVisible();
  await expect(page.getByRole('button', { name: /Confirm profile/ })).toBeEnabled();
});

test('profile keeps letter style when disabling letters, and saves a reusable template', async ({ page }) => {
  const { draft } = await setup(page);
  draft.values = { cover_letters: true, cover_letter_voice: 'Direct and professional' };
  await page.route('**/api/apply-deck/intake', route => {
    const { id, value } = route.request().postDataJSON();
    expect(id).toBe('template');
    draft.cover_template = value;
    return route.fulfill({ json: { value } });
  });
  await page.goto('/interview#review');
  await page.getByRole('button', { name: /Writing style/ }).click();
  await page.getByRole('textbox', { name: 'Writing style' }).fill('Warm and specific');
  await click(page, 'Save answer');
  await page.getByRole('button', { name: /Include a cover letter/ }).click();
  await click(page, 'No');
  await click(page, 'Save answer');
  await page.getByText('Cover letter template', { exact: true }).click();
  const template = page.getByRole('textbox', { name: 'Cover letter template' });
  await template.fill('Hello {company}');
  await click(page, 'Save template');
  await expect(page.getByText('Template saved.')).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button', { name: 'Include a cover letter No' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Writing style Warm and specific' })).toBeVisible();
  await page.getByText('Cover letter template', { exact: true }).click();
  await expect(template).toHaveValue('Hello {company}');
});

for (const width of [1280, 390]) {
  test(`weekly target opens in profile, preserves picks and handles stale saves at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 720 });
    const { draft } = await setup(page);
    draft.fields.picks = { ...years, label: 'Jobs to review' };
    draft.fields.period = { ...contact, label: 'Review period' };
    draft.missing = ['picks', 'period'];
    const weekly = { found: 1104, picked: 1081, limit: 70, revision: 3, daily_limit: 10 as number | undefined };
    await page.route('**/api/apply-deck', route => route.fulfill({ json: { weekly } }));
    let attempts = 0;
    await page.route('**/api/apply-deck/weekly-target', async route => {
      expect(route.request().method()).toBe('PUT');
      const body = route.request().postDataJSON();
      expect(body).toEqual({ limit: 5, revision: attempts < 2 ? 3 : 4 });
      if (++attempts === 1) return route.fulfill({ status: 500, json: {} });
      weekly.revision++;
      weekly.daily_limit = undefined;
      if (attempts === 2) {
        weekly.limit = 80;
        return route.fulfill({ status: 409, json: {} });
      }
      weekly.limit = 5;
      weekly.picked++;
      draft.values = { picks: 5, period: 'week' };
      draft.missing = [];
      return route.fulfill({ json: { limit: 5, revision: weekly.revision } });
    });
    await page.goto('/interview#target');
    const input = page.getByRole('spinbutton', { name: 'Weekly target' });
    await expect(input).toBeInViewport();
    await expect(input).toHaveValue('70');
    await expect(page.getByText(/removes the daily review limit/)).toBeVisible();
    await input.fill('0');
    await click(page, 'Save target');
    await expect(page.getByText(/positive whole number/)).toBeVisible();
    await input.fill('5');
    await click(page, 'Save target');
    await expect(page.getByText(/Could not save/)).toBeVisible();
    await click(page, 'Save target');
    await expect(page.getByText(/changed in another tab/)).toBeVisible();
    await expect(input).toHaveValue('80');
    await input.fill('5');
    await click(page, 'Save target');
    await expect(page.getByText('Target saved.')).toBeVisible();
    await expect(page.getByRole('button', { name: /Confirm profile/ })).toBeEnabled();
    await page.reload();
    await expect(input).toHaveValue('5');
    await expect(page.getByText('1104 found · 1082 of 5 picked this week')).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  });
}

test('a letter gets one proposal, then only the reviewed template is saved', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const { draft } = await setup(page);
  draft.tap_step = 'cover_letters';
  draft.cover_template = 'Dear {company} team,';
  const source = 'Dear Canopy, I am applying for Designer.';
  const template = 'Dear {company}, I am applying for {role}.';
  let calls = 0;
  const saves: string[] = [];
  await page.route('**/api/apply-deck/cover-letters/import*', route => {
    expect(route.request().url()).toContain('detect=true');
    expect(route.request().postDataBuffer()?.toString()).toContain(source);
    calls++;
    return route.fulfill({ json: { source, template, cost_usd: 0.006 } });
  });
  await page.route('**/api/apply-deck/intake', route => {
    const { id, value } = route.request().postDataJSON();
    expect(id).toBe('template');
    saves.push(value);
    draft.cover_template = value;
    return route.fulfill({ json: { value } });
  });
  await page.goto('/interview');
  await click(page, 'Import my letter');
  await page.getByLabel('Your letter').fill(source);
  await click(page, 'Find swaps');
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByText('{company}', { exact: true })).toBeVisible();
  expect(saves).toHaveLength(0);
  await click(page, 'Edit swaps');
  const editor = page.getByLabel('Proposed template');
  await expect(editor).toHaveValue(template);
  await editor.press('Control+End');
  await editor.press('Enter');
  await click(page, '{name}');
  await click(page, 'Preview swaps');
  await expect(dialog.getByText('{name}', { exact: true })).toBeVisible();
  expect(await dialog.evaluate(el => el.scrollWidth === el.clientWidth)).toBe(true);
  await click(page, 'Confirm template');
  await expect(dialog).toBeHidden();
  await page.reload();
  await click(page, 'Show next sample job');
  await expect(page.getByText('Canopy', { exact: true })).toBeVisible();
  expect(saves).toEqual([template + '\n{name}']);
  expect(calls).toBe(1);
});

test('skip remaining disclosures preserves existing values without inventing answers', async ({page}) => {
  const {draft, posts} = await setup(page);
  draft.tap_step = 'eeo_gender';
  draft.fields.eeo_veteran = {...contact, label: 'Veteran status'};
  draft.values = {eeo_veteran: 'Decline to answer'};
  draft.optional.push('eeo_veteran');
  draft.missing = [];
  await page.goto('/interview');
  await click(page, 'Skip remaining disclosures');
  await expect(page.getByRole('heading', { name: 'Review your profile' })).toBeVisible();
  expect(posts).toEqual([{edits: {}, tap_step: 'review'}]);
  expect(draft.values).toEqual({eeo_veteran: 'Decline to answer'});
});

test('personal facts, rule opt-out and bulk disclosure decline survive reload', async ({page}) => {
  const {draft} = await setup(page);
  const personal = ['linkedin_url', 'preferred_name', 'date_of_birth', 'gpa', 'languages', 'address_type'];
  const rule = { ...contact, group: 'Standing answers', kind: 'boolean' } as const;
  draft.fields = {
    ...Object.fromEntries(personal.map(label => [label, { ...contact, label }])),
    willing_any_location: { ...rule, label: 'Any location' },
    agree_acknowledgements: { ...rule, label: 'Consent' },
    eeo_pronouns: { ...contact, label: 'Pronouns' },
    eeo_gender: draft.fields.eeo_gender,
  };
  draft.values = {willing_any_location: true, agree_acknowledgements: true};
  draft.tap_step = 'linkedin_url';
  draft.missing = [];
  await page.goto('/interview');
  await page.getByLabel('linkedin_url').fill('https://example.test/me');
  await page.getByLabel('date_of_birth').fill('1990-05-12');
  await page.getByLabel('gpa').fill('3.25');
  await click(page, 'Next');
  await click(page, 'Consent');
  await click(page, 'Next');
  await click(page, 'Decline this and remaining disclosures');
  await expect(page.getByRole('heading', { name: 'Review your profile' })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button', { name: 'Consent No' })).toBeVisible();
  expect(draft.values).toEqual({
    willing_any_location: true, agree_acknowledgements: false, linkedin_url: 'https://example.test/me',
    date_of_birth: '1990-05-12', gpa: '3.25', eeo_pronouns: 'Decline to answer', eeo_gender: 'Decline to answer',
  });
});

test('returning candidates see unanswered personal facts and can still confirm', async ({ page }) => {
  const { draft } = await setup(page);
  draft.confirmed = true;
  draft.missing = [];
  draft.tap_step = 'review';
  draft.fields = {
    linkedin_url: { ...contact, label: 'LinkedIn URL' },
    date_of_birth: { ...contact, label: 'Date of birth' },
    eeo_pronouns: { ...contact, label: 'Pronouns' },
    eeo_gender: draft.fields.eeo_gender,
    form_prompt: { ...contact, label: 'Employer question' },
  };
  draft.values = { eeo_gender: 'Decline to answer' };
  draft.optional = ['linkedin_url', 'date_of_birth', 'eeo_pronouns', 'form_prompt'];
  await page.goto('/interview');
  await expect(page.getByRole('heading', { name: 'Review your profile' })).toBeVisible();
  await expect(page.getByText('0 required · 3 optional')).toBeVisible();
  await click(page, 'Unanswered 3');
  await expect(page.getByText('Employer question')).toHaveCount(0);
  await expect(page.getByText('Gender')).toHaveCount(0);
  await click(page, 'Add date of birth');
  await page.getByLabel('Date of birth', { exact: true }).fill('1990-05-12');
  await click(page, 'Save answer');
  await expect(page.getByRole('button', { name: 'Unanswered 2' })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button', { name: 'Date of birth 1990-05-12' })).toBeVisible();
  await expect(page.getByRole('button', { name: /Confirm profile/ })).toBeEnabled();
  await page.getByRole('link', { name: 'Back to interview' }).click();
  await expect(page.getByRole('heading', { name: 'Start with your résumé' })).toBeVisible();
});

test('cover letter choice carries across settings, interview and profile without importing text', async ({ page }) => {
  const { draft, policy } = await setup(page);
  draft.tap_step = 'cover_letters';
  draft.values.cover_letters = true;
  await page.route('**/api/settings', route => route.fulfill({ json: { model_provider: 'anthropic', locked: [] } }));
  await page.route('**/api/documents?kind=cover_letter&optional=false', route => {
    expect(route.request().postDataBuffer()?.toString()).toContain('%PDF');
    Object.assign(policy, { mode: 'pdf', optional: false, has_pdf: true });
    return route.fulfill({ json: { message: 'Saved' } });
  });

  await page.goto('/settings');
  const choice = page.getByLabel('Cover letter choice');
  await choice.selectOption('blank');
  const optional = page.getByLabel('Also include it when optional');
  await expect(optional).not.toBeChecked();
  await expect(page.getByText('Cover letter choice saved.')).toBeVisible();
  await page.reload();
  await expect(choice).toHaveValue('blank');
  await optional.check();
  await expect(page.getByRole('link', { name: 'Download PDF' })).toBeVisible();

  await page.goto('/interview');
  await expect(choice).toHaveValue('blank');
  await expect(optional).toBeChecked();
  await expect(page.getByRole('button', { name: 'Import my letter' })).toHaveCount(0);
  await choice.selectOption('pdf');
  await expect(page.getByRole('button', { name: 'Next' })).toBeDisabled();
  await page.getByLabel(/Choose PDF/).setInputFiles(sample);
  await click(page, 'Save choice');
  await expect(page.getByText('Choose a PDF up to 5 MB.')).toBeVisible();
  await page.getByLabel(/Choose PDF/).setInputFiles({ name: 'letter.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF') });
  await click(page, 'Save choice');
  await expect(page.getByLabel(/Replace saved PDF/)).toBeVisible();

  await page.goto('/interview#review');
  await expect(choice).toHaveValue('pdf');
  await expect(page.getByText('Cover letter template', { exact: true })).toHaveCount(0);
  await choice.selectOption('text');
  await page.getByLabel('Cover letter text').fill('I am interested in {role} at {company}.');
  await click(page, 'Save choice');
  await expect(page.getByText('Cover letter choice saved.')).toBeVisible();
  await page.reload();
  await expect(page.getByLabel('Cover letter text')).toHaveValue('I am interested in {role} at {company}.');
});

test('role suggestions prefer the exact family and count only questions in this section', async ({page}) => {
  const {draft} = await setup(page);
  draft.tap_step = 'target_roles';
  draft.values = {target_roles:['QA Engineer'], adjacent_roles:[]};
  await page.route('**/api/finder/options', r => r.fulfill({json:{
    roles:{qa:['QA Engineer','Test Engineer'], deployment:['Forward Deployed Engineer','Deployment Engineer']},
    rule_schema:{$defs:{job_family:{oneOf:[]}}},
  }}));
  await page.goto('/interview');
  await expect(page.getByText('Search · 2 of 2')).toBeVisible();
  const group = page.getByRole('group', {name:'Related roles'});
  await expect(group.getByRole('button', {name:'Test Engineer'})).toHaveAttribute('title', 'Related to QA Engineer');
  await expect(group.getByText(/Deploy/)).toHaveCount(0);
  await page.getByLabel('Job title').fill('Deployment Engineer');
  await expect(page.getByRole('button', {name:'Add', exact:true})).toBeEnabled();
});

import { expect, test, type Page } from '@playwright/test';

const click = (page: Page, name: string) => page.getByRole('button', { name, exact: true }).click();

async function setup(page: Page) {
  await page.route('**/api/**', route => route.abort());
}

test('daily limits and automation require an explicit save and survive reload', async ({ page }) => {
  let policy = { daily_apply_cap: 10, autonomy_level: 'approve_every' };
  await setup(page);
  await page.route('**/api/profile/onboarding', route => route.fulfill({
    json: { policy, timezone: 'America/Chicago', submit_enabled: false, threshold: 80 },
  }));
  await page.route('**/api/profile/autonomy', route => {
    policy = route.request().postDataJSON();
    return route.fulfill({ json: policy });
  });
  await page.goto('/interview#automation');
  await expect(page.getByText(/Draft only/)).toBeVisible();
  await page.getByLabel('Daily apply cap').fill('4');
  const mode = page.getByRole('radio', { name: /Auto-apply with a minimum score of 80/ });
  await mode.check();
  expect(policy.daily_apply_cap).toBe(10);
  await click(page, 'Save controls');
  await expect(page.getByRole('status')).toHaveText('Application controls saved.');
  expect(policy).toEqual({ daily_apply_cap: 4, autonomy_level: 'auto_threshold' });
  await page.reload();
  await expect(mode).toBeChecked();
  await expect(page.getByLabel('Daily apply cap')).toHaveValue('4');
});

test('one fact covers two jobs, followed by a checked paragraph from raw notes', async ({ page }) => {
  await page.addInitScript(() => Object.assign(window, { SpeechRecognition: undefined, webkitSpeechRecognition: undefined }));
  await setup(page);
  const shared = {
    finder_id: 7, version: 1, field_id: 'example', label: 'Tell us about your favorite project.',
    companies: ['Apples', 'Oranges'], count: 2, can_dictate: true,
    drafts: ['Built an internal scheduler.', 'Created a booking tool.'], options: [],
    occurrences: [{ finder_id: 7, field_id: 'example' }, { finder_id: 8, field_id: 'project' }],
  };
  const facts = [shared, { ...shared, version: 2, field_id: 'example2', label: 'Describe a launch.', drafts: [] }];
  const answers: unknown[] = [];
  await page.route('**/api/apply-deck/missing-facts', route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: { facts } });
    const body = route.request().postDataJSON();
    answers.push(body);
    facts.shift();
    return route.fulfill({ json: { answer: body.choice ?? 'I launched a booking tool.' } });
  });
  await page.goto('about:blank');
  await page.goto('/interview#missing');
  await expect(page.getByText(/Apples · Oranges/)).toBeVisible();
  await expect(page.getByText('Describe a launch.')).toHaveCount(0);
  await page.getByRole('button', { name: /Draft B/ }).click();
  await expect(page.getByText('Created a booking tool.', { exact: true })).toBeVisible();
  await expect(page.getByRole('group', { name: 'Describe a launch.' })).toBeVisible();
  await click(page, 'Dictate raw thoughts');
  await expect(page.getByText(/isn’t available in this browser/)).toBeVisible();
  const notes = page.getByLabel('Raw thoughts');
  await notes.fill('  uh, launched a booking tool  ');
  await page.route('**/api/apply-deck/missing-facts', route =>
    route.fulfill({ status: 409, json: { detail: 'Could not verify the answer.' } }), { times: 1 });
  await click(page, 'Draft & save');
  await expect(page.getByRole('main').getByRole('alert')).toHaveText('Could not verify the answer.');
  await expect(notes).toHaveValue('  uh, launched a booking tool  ');
  await click(page, 'Draft & save');
  await expect(page.getByText('I launched a booking tool.')).toBeVisible();
  await expect(page.getByText(/No shared questions left/)).toBeVisible();
  expect(answers).toEqual([
    { finder_id: 7, version: 1, field_id: 'example', choice: shared.drafts[1] },
    { finder_id: 7, version: 2, field_id: 'example2', raw_thoughts: 'uh, launched a booking tool' },
  ]);
});

test('ranked answers show actual impact, keep skipped facts open and require explicit confirmation', async ({ page }) => {
  await setup(page);
  const question = {
    finder_id: 7, version: 1, field_id: 'work', label: 'Tell me about your last role.', token: 'work',
    companies: ['Apples', 'Oranges'], count: 6, required_count: 5, cards: 2, can_dictate: true, options: [], drafts: [],
  };
  const skipped = { ...question, label: 'Years using SQL', token: 'sql', format: 'years' };
  const parts = [
    { ...question, token: 'title', label: 'Job title', required_count: 2 },
    { ...question, token: 'start', label: 'Start date', format: 'date', required_count: 2 },
    { ...question, token: 'end', label: 'End date', format: 'date', required_count: 1, cards: 1 },
  ];
  const consent = { ...question, token: 'consent', label: 'Do you agree?', confirm: true,
    description: 'The interview may be recorded.', options: ['Yes', 'No'],
    links: ['https://studio.example/policy', 'http://unsafe.example', 'https://user@unsafe.example'] };
  const posts: unknown[] = [];
  await page.route('**/api/apply-deck/missing-facts', route => {
    if (route.request().method() === 'GET') {
      const facts = posts.length ? [skipped, parts[2]] : [skipped, { ...question, parts }, consent];
      return route.fulfill({ json: { facts, company_drafts_pending: true } });
    }
    posts.push(route.request().postDataJSON());
    return route.fulfill({ json: { answer: posts.length === 1 ? 'Designer' : 'No', fields: 4, groups: 3, cards: 2 } });
  });
  await page.route('**/api/apply-deck/company-drafts', route => route.fulfill({ json: { fields: 2 } }));
  await page.goto('about:blank');
  await page.goto('/interview#missing');
  await click(page, 'Draft company answers for review');
  await expect(page.getByText(/Drafted 2 company answers/)).toBeVisible();
  await click(page, 'Skip question');
  await expect(page.getByText('5 fields across 2 jobs')).toBeVisible();
  await page.getByRole('textbox', { name: 'Job title' }).fill(' Designer ');
  await page.getByRole('group', { name: 'Start date' }).locator('input').fill('2024-03-04');
  await click(page, 'Save answers');
  expect(posts).toEqual([{ entries: [{ token: 'title', value: 'Designer' }, { token: 'start', value: '2024-03-04' }] }]);
  await expect(page.getByText(/Filled 4 fields across 2 jobs/)).toBeVisible();
  await expect(page.getByText('The interview may be recorded.')).toBeVisible();
  await expect(page.getByRole('link', { name: 'https://studio.example/policy' })).toHaveAttribute('rel', 'noreferrer');
  await expect(page.getByRole('link', { name: /unsafe.example/ })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Confirm answer' })).toBeDisabled();
  await click(page, 'No');
  expect(posts).toHaveLength(1);
  await click(page, 'Confirm answer');
  await expect(page.getByText(/8 fields filled/)).toBeVisible();
  expect(posts[1]).toEqual({ entries: [{ token: 'consent', value: 'No' }] });
  await click(page, 'Review skipped questions');
  await expect(page.getByRole('spinbutton', { name: 'Years using SQL' })).toBeVisible();
  await click(page, 'Skip question');
  await expect(page.getByRole('heading', { name: 'End date' })).toBeVisible();
});

test('a short round pauses after twenty prompts and dictation needs a save', async ({ page }) => {
  await page.addInitScript(() => {
    class Speech {
      onresult!: (event: unknown) => void;
      onend!: () => void;
      start() { this.onresult({ results: [[{ transcript: 'Available' }]] }); }
      stop() { this.onend(); }
      abort() {}
    }
    Object.assign(window, { SpeechRecognition: Speech });
  });
  await setup(page);
  const facts = Array.from({ length: 21 }, (_, i) => ({
    token: 'time' + i, label: 'Schedule ' + i, cards: 1, required_count: 1, companies: ['Studio'],
    title: 'Designer', options: [], drafts: [], can_dictate: true,
  }));
  const posts: unknown[] = [];
  await page.route('**/api/apply-deck/missing-facts', route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: { facts } });
    posts.push(route.request().postDataJSON());
    return route.fulfill({ json: { answer: 'Available', fields: 1, groups: 1, cards: 1 } });
  });
  await page.goto('about:blank');
  await page.goto('/interview#missing');
  await expect(page.getByText(/20 left this round/)).toBeVisible();
  await click(page, 'Skip question');
  await click(page, 'Dictate');
  await expect(page.getByRole('button', { name: 'Save answer' })).toBeDisabled();
  await click(page, 'Stop dictation');
  expect(posts).toEqual([]);
  await click(page, 'Save answer');
  await expect(page.getByText(/1 field filled · 18 left/)).toBeVisible();
  for (let i = 0; i < 18; i++) await click(page, 'Skip question');
  await click(page, 'Continue review');
  await expect(page.getByRole('heading', { name: 'Schedule 20' })).toBeVisible();
  await click(page, 'Skip question');
  await click(page, 'Review skipped questions');
  await expect(page.getByRole('heading', { name: 'Schedule 0' })).toBeVisible();
  expect(posts).toEqual([{ entries: [{ token: 'time1', value: 'Available' }] }]);
});

test('repeated confirmations list every job and preserve the unsaved interview reply', async ({ page }) => {
  await setup(page);
  const fact = { cards: 2, required_count: 2, token: 'travel', label: 'Travel time', options: [],
    companies: ['Studio'], drafts: [], can_dictate: true };
  const policy = { ...fact, confirm: true, jobs: ['Studio · QA', 'Studio · Designer'], options: ['Yes', 'No'] };
  await page.route('**/api/apply-deck/missing-facts', route =>
    route.fulfill({ json: { facts: [fact], repeated_confirmations: [
      { ...policy, label: 'Do you agree?', token: 'policy' },
      { ...policy, label: 'Have you read the notice?', token: 'notice' },
    ] } }));
  const posts: unknown[] = [];
  await page.route('**/api/apply-deck/repeated-confirmations', route => {
    posts.push(route.request().postDataJSON());
    return route.fulfill({ json: { answer: 'One card changed', fields: 1, cards: 1, groups: 1 } });
  });
  await page.goto('about:blank');
  await page.goto('/interview#missing');
  const input = page.getByRole('textbox', { name: 'Travel time' });
  await input.fill('One hour');
  await click(page, 'Review repeated confirmations');
  const dialog = page.getByRole('dialog', { name: 'Repeated confirmations' });
  await expect(dialog.getByRole('listitem')).toHaveText(policy.jobs);
  await click(page, 'Yes');
  await click(page, 'Skip confirmation');
  await expect(dialog.getByRole('button', { name: 'Confirm for 2 jobs' })).toBeDisabled();
  await click(page, 'No');
  expect(posts).toEqual([]);
  await click(page, 'Confirm for 2 jobs');
  await expect(dialog.getByRole('status')).toContainText('One card changed · Filled 1 field across 1 job');
  await click(page, 'Back to interview');
  await expect(input).toHaveValue('One hour');
  expect(posts).toEqual([{ token: 'notice', value: 'No' }]);
});

test('single-job follow-ups stay available outside the shared interview', async ({ page }) => {
  await setup(page);
  const question = {
    token: 'a', cards: 1, required_count: 1, finder_id: 1, version: 1, field_id: 'example',
    companies: ['Test Studio'], count: 1, options: ['Yes', 'No'], drafts: [],
    can_dictate: false, occurrences: [{ finder_id: 1, field_id: 'example' }],
  };
  await page.route('**/api/apply-deck/missing-facts', route => route.fulfill({ json: { facts: [
    { ...question, job_specific: true, label: 'Can you work the schedule for this opening?' },
    { ...question, token: 'b', label: 'Which degree have you completed?' },
  ] } }));
  await page.goto('about:blank');
  await page.goto('/interview#missing');
  await expect(page.getByRole('heading', { name: 'Which degree have you completed?' })).toBeVisible();
  await page.getByRole('link', { name: 'Job-specific questions · 1' }).click();
  await expect(page.getByRole('heading', { name: 'Can you work the schedule for this opening?' })).toBeVisible();
  await page.getByRole('link', { name: 'Missing facts · 1' }).click();
  await expect(page.getByRole('heading', { name: 'Which degree have you completed?' })).toBeVisible();
});

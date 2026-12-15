import { expect, test, type Page } from '@playwright/test';

const click = (page: Page, name: string) => page.getByRole('button', { name, exact: true }).click();
const topic = (page: Page, name: string) => page.getByLabel('Interview topic').selectOption(name);

async function setup(page: Page, locations = '', saved: Record<string, string> = {}) {
  const questions = [
    ['legal_name', 'Legal name', 'text'], ['email', 'Email', 'email'], ['phone', 'Phone', 'phone'],
    ['city', 'City', 'text'], ['target_roles', 'Target roles', 'list'], ['locations', 'Locations', 'list'],
    ['workplace_types', 'Workplace', 'list'], ['salary_floor', 'Salary floor', 'salary'], ['work_authorization', 'Authorized?', 'yes_no'],
    ['sponsorship', 'Require sponsorship?', 'yes_no'], ['start_date', 'Start date', 'date'],
    ['daily_apply_cap', 'Daily limit', 'number'], ['autonomy_level', 'When to apply?', 'select'],
  ].map(([id, question, type]) => ({ id, question, type, answer: saved[id] ?? (id === 'locations' ? locations : ''), fact_id: '' }));
  let policy = { daily_apply_cap: 10, autonomy_level: 'approve_every' };
  const documents: string[] = [];
  const writes: string[] = [];
  const payloads: unknown[] = [];
  await page.route('**/api/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname.slice(5);
    if (request.method() !== 'GET') writes.push(request.method() + ' ' + path);
    if (request.postData() && !path.startsWith('profile/import/')) payloads.push(request.postDataJSON());
    if (path === 'apply-deck/missing-facts') return route.fulfill({ json: { facts: [] } });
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
  await page.goto('/interview#' + (Object.keys(saved).length || locations ? 'remaining' : 'documents'));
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
  await expect(page.getByRole('heading', { name: 'Phone' })).toBeVisible();
  await page.getByText('Saved in your profile (2)').click();
  await expect(page.getByText('Ada Example')).toBeVisible();
  await click('Edit Email');
  const reply = page.getByLabel('Your answer');
  await expect(reply).toHaveValue('user@example.test');
  await reply.fill('edited@example.test');
  await click('Send answer');
  await expect(page.getByText('Saved to your profile.', { exact: true })).toBeVisible();
  await topic(page, 'search');
  await click('QA Engineer');
  await click('Software Engineer');
  await click('QA Engineer');
  await click('Send answer');
  await click('Chicago, IL');
  await click('Seattle, WA');
  await click('Send answer');
  await click('Remote');
  await click('Hybrid');
  await click('Send answer');
  await click('$100k');
  await page.getByRole('group', { name: 'Authorized?' }).getByRole('button', { name: 'Yes' }).click();
  await page.getByRole('group', { name: 'Require sponsorship?' }).getByRole('button', { name: 'No' }).click();
  await click('1 month');
  await click('20');
  await expect(page.getByRole('radio', { name: /Approve every/ })).toBeChecked();
  await expect(page.getByText(/Draft only/)).toBeVisible();
  await page.getByRole('radio', { name: /Auto-apply with a minimum score of 80\/100/ }).click();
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
  await click('20');
  await expect(page.getByRole('radio', { name: /minimum score/ })).toBeChecked();
  await topic(page, 'contact');
  await click('Skip question');
  await expect(reply).toHaveValue('edited@example.test');
});

test('custom choices and ready-card policy save and reopen', async ({ page }) => {
  const { payloads } = await setup(page);
  await topic(page, 'search');
  const reply = page.getByLabel('Your answer');
  await reply.fill('Test Lead');
  await reply.press('Enter');
  await expect(page.getByText('Test Lead', { exact: true }).filter({ visible: true })).toBeVisible();
  await click(page, 'Skip question');
  await click(page, 'Skip question');
  await reply.fill('95000');
  await click(page, 'Send answer');
  await topic(page, 'automation');
  await reply.fill('4');
  await click(page, 'Send answer');
  await page.getByRole('radio', { name: /Auto-apply to ready/ }).check();
  await page.getByRole('button', { name: /Save and open/ }).click();
  await expect(page).toHaveURL(/\/apply$/);
  expect(payloads).toEqual([
    { question_id: 'target_roles', answer: 'Test Lead' },
    { question_id: 'salary_floor', answer: '95000' },
    { daily_apply_cap: 4, autonomy_level: 'auto_ready' },
  ]);
  await page.goto('/interview#automation');
  await expect(reply).toHaveValue('4');
  await click(page, 'Send answer');
  await expect(page.getByRole('radio', { name: /Auto-apply to ready/ })).toBeChecked();
});

test('earlier Remote locations keep workplace preferences when cities change', async ({ page }) => {
  const { payloads } = await setup(page, 'Chicago, IL; Remote');
  await topic(page, 'search');
  await click(page, 'Skip question');
  await click(page, 'Send answer');
  await expect(page.getByRole('button', { name: 'Remote', pressed: true })).toBeVisible();
  await click(page, 'Send answer');
  await click(page, 'Skip question');
  await expect(page).toHaveURL(/#eligibility$/);
  expect(payloads).toEqual([]);
  await topic(page, 'search');
  await click(page, 'Skip question');
  await click(page, 'Seattle, WA');
  await click(page, 'Send answer');
  await expect(page.getByRole('button', { name: 'Remote', pressed: true })).toBeVisible();
  expect(payloads).toEqual([
    { question_id: 'workplace_types', answer: 'Remote; Hybrid; Onsite' },
    { question_id: 'locations', answer: 'Chicago, IL; Seattle, WA' },
  ]);
});

test('every first-run question can be skipped without writes', async ({ page }) => {
  const { writes } = await setup(page);
  await click(page, 'Continue');
  for (let index = 0; index < 13; index++) await click(page, 'Skip question');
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

test('dictation previews speech and waits for confirmation before saving', async ({ page }) => {
  await page.addInitScript(() => {
    class Speech {
      onresult!: (event: unknown) => void;
      onend!: () => void;
      start() {
        for (const transcript of ['Test', 'Test Lead']) this.onresult({ results: [[{ transcript }]] });
      }
      stop() { this.onend(); }
      abort() {}
    }
    Object.assign(window, { SpeechRecognition: Speech });
  });
  const { payloads } = await setup(page);
  await topic(page, 'search');
  await click(page, 'Dictate');
  await expect(page.getByLabel('Your answer')).toHaveValue('Test Lead');
  await expect(page.getByRole('button', { name: 'Send answer' })).toBeDisabled();
  await click(page, 'Stop dictation');
  expect(payloads).toEqual([]);
  await click(page, 'Send answer');
  await expect(page.getByRole('heading', { name: 'Locations' })).toBeVisible();
  await expect(page.getByText('Test Lead', { exact: true }).filter({ visible: true })).toBeVisible();
  expect(payloads).toEqual([{ question_id: 'target_roles', answer: 'Test Lead' }]);
});

test('returning users see only open questions, then missing facts from the deck', async ({ page }) => {
  const { writes } = await setup(page, 'Chicago, IL', {
    legal_name: 'Ada Example', email: 'ada@example.test', phone: '312-555-0123',
    target_roles: 'Developer', workplace_types: 'Hybrid', salary_floor: '100000',
    work_authorization: 'yes', sponsorship: 'no', start_date: '2027-04-09',
  });
  await page.route('**/api/apply-deck/missing-facts', route => route.fulfill({ json: { facts: [{
    finder_id: 12, field_id: 'travel', label: 'Can you travel?', companies: ['Example Co'],
    drafts: [], options: ['Yes', 'No'], version: 1,
  }] } }));
  await page.reload();
  await expect(page.getByRole('heading', { name: 'City' })).toBeVisible();
  const saved = page.getByText('Saved in your profile (10)');
  await expect(saved).toBeVisible();
  await expect(page.getByText('Ada Example')).toBeHidden();
  await expect(page.getByText('Show my saved answer')).toHaveCount(0);
  await saved.click();
  await expect(page.getByText('Ada Example')).toBeVisible();
  await expect(page.getByText('••• ••• 0123')).toBeVisible();
  await click(page, 'Edit Phone');
  await expect(page.getByLabel('Your answer')).toHaveValue('312-555-0123');
  await click(page, 'Cancel edit');
  await expect(page.getByRole('heading', { name: 'City' })).toBeVisible();
  expect(writes).toEqual([]);
  await page.getByLabel('Your answer').fill('Chicago');
  await click(page, 'Send answer');
  await expect(page.getByRole('group', { name: 'Can you travel?' })).toBeVisible();
  await page.goto('about:blank');
  await page.goto('/interview#remaining');
  await expect(page.getByRole('group', { name: 'Can you travel?' })).toBeVisible();
  await expect(page.getByText('Saved in your profile (11)')).toBeVisible();
  expect(writes).toEqual(['POST profile/onboarding/answers']);
});

test('saved Finder workplace wins over an inferred city preference', async ({ page }) => {
  const { writes } = await setup(page, 'Chicago, IL', { workplace_types: 'Remote' });
  await topic(page, 'search');
  await click(page, 'Skip question');
  await click(page, 'Skip question');
  await expect(page.getByRole('button', { name: 'Remote', pressed: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Onsite', pressed: false })).toBeVisible();
  expect(writes).toEqual([]);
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
  await click(page, 'Continue interview');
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

test('returning remote-only candidates keep their location answer', async ({ page }) => {
  const { writes } = await setup(page, 'Remote', {
    legal_name: 'Ada Example', email: 'ada@example.test', phone: '312-555-0123',
    target_roles: 'Developer', city: 'New York', salary_floor: '100000',
    work_authorization: 'yes', sponsorship: 'no', start_date: '2027-04-09',
  });
  await expect(page.getByRole('heading', { name: 'You’re all caught up.' })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('heading', { name: 'You’re all caught up.' })).toBeVisible();
  expect(writes).toEqual([]);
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
  await click(page, 'Job-specific questions · 1');
  await expect(page.getByRole('heading', { name: 'Can you work the schedule for this opening?' })).toBeVisible();
  await click(page, 'Missing facts · 1');
  await expect(page.getByRole('heading', { name: 'Which degree have you completed?' })).toBeVisible();
});

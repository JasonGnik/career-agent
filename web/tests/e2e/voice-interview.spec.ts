import { expect, test, type Page } from '@playwright/test';

async function setup(page: Page, topic: 'remaining' | 'contact') {
  await page.addInitScript(() => {
    class Prompt {
      constructor(public text: string) {}
      onend!: () => void;
    }
    class Recognition {
      onresult!: (event: unknown) => void;
      start() { active = this; }
      abort() {}
    }
    let active: Recognition;
    let question: Prompt;
    const spoken: string[] = [];
    Object.defineProperty(window, 'speechSynthesis', { value: {
      speak(prompt: Prompt) {
        question = prompt;
        spoken.push(prompt.text);
      },
      cancel() {},
    } });
    Object.assign(window, {
      spoken, SpeechRecognition: Recognition, SpeechSynthesisUtterance: Prompt,
      finishPrompt() { question.onend(); return question.text; },
      hear(transcript: string) {
        active.onresult({ results: [Object.assign([{ transcript }], { isFinal: true })] });
      },
    });
  });

  const questions = [
    ['legal_name', 'Your legal name?', 'text'],
    ...(topic === 'contact' ? [['email', 'Your email?', 'email'], ['phone', 'Your phone?', 'phone']] : []),
    ['city', 'Your city?', 'text'],
    ['work_authorization', 'Authorized to work?', 'yes_no'],
  ].map(([id, question, type]) => ({ id, question, type, answer: '', fact_id: null }));
  const writes: unknown[] = [];
  await page.route('**/api/**', route => {
    const request = route.request();
    if (request.method() !== 'GET') writes.push([request.method(), new URL(request.url()).pathname, request.postDataJSON()]);
    if (request.url().endsWith('/profile/onboarding/answers')) {
      const { question_id, answer } = request.postDataJSON();
      questions.find(q => q.id === question_id)!.answer = answer;
      return route.fulfill({ json: {} });
    }
    if (request.url().endsWith('/profile/onboarding')) {
      return route.fulfill({ json: { questions, documents: [], policy: {} } });
    }
    if (request.url().endsWith('/missing-facts')) return route.fulfill({ json: { facts: [] } });
    return route.abort();
  });
  await page.goto('/interview#' + topic);
  const button = (name: string) => page.getByRole('button', { name, exact: true });
  const finish = () => page.evaluate(() => Reflect.get(window, 'finishPrompt')());
  const hear = (value: string) => page.evaluate(text => Reflect.get(window, 'hear')(text), value);
  return { button, finish, hear, writes };
}

test('only reviewed corrections reach the profile, then eligibility stays manual', async ({ page }) => {
  const { button, finish, hear, writes } = await setup(page, 'remaining');
  await button('Start voice interview').click();
  expect(await finish()).toBe('Your legal name?');
  await hear('Ada Wrong');
  await button('Retry').click();
  await hear('Late Answer');
  expect(await finish()).toBe('Your legal name?');
  await hear('Ada de Silva');
  await expect(page.getByText(/First name: Ada.*Last name: de Silva/)).toBeVisible();
  expect(writes).toEqual([]);
  await button('Confirm answer').click();
  await expect(page.getByText(/Speaking the question/)).toBeVisible();
  expect(await finish()).toBe('Your city?');
  await button('End interview').click();
  await hear('Late City');
  await expect(button('Confirm answer')).toHaveCount(0);
  expect(writes).toEqual([['POST', '/api/profile/onboarding/answers', { question_id: 'legal_name', answer: 'Ada de Silva' }]]);
  await button('Start voice interview').click();
  await finish();
  await hear('Chicago, IL');
  await button('Confirm answer').click();
  await expect(button('Yes')).toBeVisible();
  await expect(button('Start voice interview')).toHaveCount(0);
  await page.getByText('Confirmed voice notes (2)').click();
  await expect(page.locator('details[open]')).toContainText('Ada de Silva');
  expect(writes.slice(1)).toEqual([['POST', '/api/profile/onboarding/answers', { question_id: 'city', answer: 'Chicago, IL' }]]);
});

for (const mode of ['typed', 'voice']) {
  test(mode + ' name preserves the preview and pauses for manual contact details', async ({ page }) => {
    const { button, finish, hear, writes } = await setup(page, 'contact');
    const input = page.getByLabel('Your answer');
    const start = button('Start voice interview');
    const name = 'José\u3000de  la\u00a0Cruz';
    await expect(page.getByText(/name and city only/i)).toBeVisible();
    if (mode === 'voice') {
      await start.click();
      await finish();
      await hear('Ada\u0085de Silva');
      await expect(page.getByRole('status').filter({ hasText: /unsupported/i })).toBeVisible();
      await expect(button('Confirm answer')).toHaveCount(0);
      await start.click();
      await finish();
      await hear(name);
    } else {
      for (const invalid of ['\ufeffAda Lee', 'Ada\u200b Lee', 'Ada\nLee']) {
        await input.fill(invalid);
        await expect(page.getByRole('alert').filter({ hasText: /unsupported/i })).toBeVisible();
        await expect(button('Send answer')).toBeDisabled();
        await input.press('Enter');
      }
      await input.fill(name);
    }
    const parts = page.locator('.name-preview strong');
    await expect(parts).toHaveCount(2);
    expect(await parts.allTextContents()).toEqual(['José', 'de  la\u00a0Cruz']);
    await expect(parts.last()).toHaveCSS('white-space', 'pre-wrap');
    expect(writes).toEqual([]);
    await button(mode === 'voice' ? 'Confirm answer' : 'Send answer').click();
    for (const [id, value] of [['email', 'ada@example.test'], ['phone', '312-555-0123']]) {
      await expect(page.getByRole('heading', { name: 'Your ' + id + '?' })).toBeVisible();
      await expect(start).toHaveCount(0);
      await expect(button('Dictate')).toHaveCount(0);
      await input.fill(value);
      await button('Send answer').click();
    }
    await expect(start).toBeVisible();
    expect(await page.evaluate(() => Reflect.get(window, 'spoken'))).toEqual(
      mode === 'voice' ? ['Your legal name?', 'Your legal name?'] : []);
    await start.click();
    expect(await finish()).toBe('Your city?');
    await button('End interview').click();
    expect(writes).toEqual([
      ['POST', '/api/profile/onboarding/answers', { question_id: 'legal_name', answer: name }],
      ['POST', '/api/profile/onboarding/answers', { question_id: 'email', answer: 'ada@example.test' }],
      ['POST', '/api/profile/onboarding/answers', { question_id: 'phone', answer: '312-555-0123' }],
    ]);
  });
}

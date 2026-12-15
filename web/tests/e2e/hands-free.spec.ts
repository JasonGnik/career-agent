import { expect, test, type Page } from '@playwright/test';

type Voice = {
  spoken: string[];
  finishReading: () => void;
  result: (text: string, final: boolean) => void;
};

async function setup(page: Page) {
  await page.addInitScript(() => {
    const voice: Voice = { spoken: [], result() {}, finishReading() {} };
    class Recognition {
      onresult!: (event: unknown) => void;
      onend!: () => void;
      start() {
        voice.result = (transcript, isFinal) =>
          this.onresult({ results: [Object.assign([{ transcript }], { isFinal })] });
      }
      stop() { this.onend(); }
      abort() { this.onend(); }
    }
    Object.assign(window, { voice, SpeechRecognition: Recognition });
    Object.defineProperty(window, 'speechSynthesis', { value: {
      speak(question: SpeechSynthesisUtterance) {
        voice.spoken.push(question.text);
        voice.finishReading = () => question.dispatchEvent(new Event('end'));
      },
      cancel() {},
    } });
  });
  const replies: string[] = [];
  await page.route('**/api/profile/intake', route => {
    const body = route.request().postDataJSON();
    if (body) replies.push(body.text);
    return route.fulfill({ json: {
      fields: {
        city: { label: 'City', group: 'About you', kind: 'text', options: {} },
        picks: { label: 'Jobs to review', group: 'Review pace', kind: 'number', options: {} },
      },
      values: { ...replies.length && { city: 'Chicago' }, ...replies.length > 1 && { picks: 50, period: 'week' } },
      missing: ['city', 'picks'].slice(replies.length), optional: [], issues: {}, turns: [],
      confirmed: false, changed: body ? [body.focus] : [],
    } });
  });
  await page.goto('/interview');
  await expect(page.getByLabel('Your answer')).toBeVisible();
  await page.clock.install();
  const voice = await page.evaluateHandle(() => Reflect.get(window, 'voice') as Voice);
  return {
    replies,
    result: (text: string, final = true) => voice.evaluate((v, args) => v.result(args.text, args.final), { text, final }),
    spoken: () => voice.evaluate(v => v.spoken),
    finishReading: () => voice.evaluate(v => v.finishReading()),
  };
}

test('pause and next send one final answer each, waiting for readback before reopening the mic', async ({ page }) => {
  const { replies, result, spoken, finishReading } = await setup(page);
  const listening = page.getByRole('button', { name: 'Stop dictation' });
  await page.getByLabel('Keep listening between replies').check();
  expect(await spoken()).toEqual([]);
  await page.getByLabel('Talk to me').check();
  await expect.poll(spoken).toEqual(['Where do you live now?']);
  await finishReading();
  await page.getByRole('button', { name: 'Dictate' }).click();
  await result('Boston');
  await result('Boston, actually', false);
  await page.clock.fastForward(3000);
  await expect(page.getByLabel('Your answer')).toHaveValue('Boston, actually');
  expect(replies).toEqual([]);
  await result('Boston, actually Chicago.');
  await page.clock.fastForward(3000);
  await expect.poll(spoken).toEqual(['Where do you live now?', 'How many jobs would you like to review each day or week?']);
  await expect(listening).toHaveCount(0);
  await finishReading();
  await expect(listening).toBeVisible();
  await result('50 per week. Next.');
  await expect.poll(spoken).toHaveLength(3);
  expect(replies).toEqual(['Boston, actually Chicago.', '50 per week.']);
  await finishReading();
  await expect(listening).toBeVisible();
  await result('Wait. Stop dictation.');
  await expect(page.getByLabel('Your answer')).toHaveValue('Wait.');
  await expect(listening).toHaveCount(0);
  expect(replies).toHaveLength(2);
});

test('a manual stop cancels a pending pause, and ordinary dictation never auto-sends', async ({ page }) => {
  const { replies, result, spoken } = await setup(page);
  const keep = page.getByLabel('Keep listening between replies');
  const start = page.getByRole('button', { name: 'Dictate' });
  await keep.check();
  await start.click();
  await result('Portland');
  await page.getByRole('button', { name: 'Stop dictation' }).click();
  await page.clock.fastForward(3000);
  await keep.uncheck();
  await start.click();
  await result('is where I want to live next');
  await page.clock.fastForward(3000);
  await expect(page.getByLabel('Your answer')).toHaveValue('Portland is where I want to live next');
  expect(replies).toEqual([]);
  expect(await spoken()).toEqual([]);
});

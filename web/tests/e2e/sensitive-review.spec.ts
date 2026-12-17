import {expect, test} from '@playwright/test';
import type {Card} from '../../app/apply/state';

test('required history needs a decision on each field before the missing answer override', async ({page}) => {
  const card: Card = {
    finder_id: 1, version: 1, status: 'needs_you', reason: '',
    job: {company: 'Studio', title: 'Engineer', location: 'Remote', ats: 'greenhouse', url: 'https://job-boards.greenhouse.io/example/jobs/1'},
    form: {fields: [
      {id: 'title', type: 'text', label: 'Most recent job title', required: true, options: []},
      {id: 'past', type: 'boolean', label: 'Have you worked here before?', required: true, options: []},
      {id: 'city', type: 'text', label: 'City', required: true, options: []},
    ]},
    review_question_ids: ['title', 'past', 'city'], confirmation_ids: ['title', 'past'],
    answers: {
      title: {source: 'work history proposal', value: 'Engineer', needs_review: true, reason: 'Check your title.'},
      past: {source: 'personal decision', value: null, needs_review: true, reason: 'Choose an answer.'},
      city: {source: '', value: null, needs_review: true, reason: ''},
    },
  };
  const decisions: object[] = [];
  await page.route('**/api/apply-deck/version', route => route.fulfill({json: {version: '1'}}));
  await page.route('**/api/apply-deck', route => route.fulfill({json: {
    version: '1', cards: [card], counts: {}, cost_usd: 0, unprepared: 0, submit_enabled: false,
  }}));
  await page.route('**/api/apply-deck/1/decision', route => {
    decisions.push(route.request().postDataJSON());
    return route.fulfill({json: {status: 'filling'}});
  });
  await page.goto('/apply');
  const apply = page.getByRole('button', {name:'Yes — Dry run', exact: true});
  const override = page.getByRole('button', {name: 'Preview with blanks'});
  await apply.click();
  await expect(apply).toBeDisabled();
  await expect(override).toHaveCount(0);
  const title = page.getByRole('textbox', {name: 'Most recent job title'});
  await title.fill('Designer');
  await expect(page.getByRole('button', {name: 'Confirm this answer'})).toHaveCount(0);
  await title.fill(' Engineer ');
  await page.getByRole('button', {name: 'Confirm this answer'}).click();
  await expect(override).toHaveCount(0);
  await page.keyboard.press('y');
  expect(decisions).toEqual([]);
  await page.getByRole('combobox', {name: 'Have you worked here before?'}).selectOption('No');
  await override.click();
  await expect.poll(() => decisions).toMatchObject([{
    action: 'accept', anyway: true, confirmed_fields: ['title'],
    edits: {title: ' Engineer ', past: 'No'}, reviewed_answers: {title: 'Engineer', past: null, city: null},
  }]);
});

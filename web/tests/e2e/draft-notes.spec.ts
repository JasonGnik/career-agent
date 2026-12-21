import { expect, test } from '@playwright/test';
import type { Card } from '../../app/apply/state';

for (const missing of [false, true]) {
  test(`Draft with AI keeps notes editable in ${missing ? 'Needs review' : 'Application answers'}`, async ({page}) => {
    const label = 'Describe a project you built.';
    const notes = 'um built a tool, invoices';
    const answer = 'I built a tool for invoices.';
    const card: Card = {finder_id: 5, version: 2, status: 'needs_you', reason: '',
      job: {company: 'Studio', title: 'Builder', location: 'Remote', url: 'https://jobs.lever.co/studio/5'},
      form: {fields: [{id: 'story', label, type: 'textarea', required: true, options: []}]},
      review_question_ids: ['story'], note_draft_ids: ['story']};
    await page.route('**/api/apply-deck', r => r.fulfill({json: {cards: [card], counts: {}, cost_usd: 0, unprepared: 0}}));
    const saved: unknown[] = [];
    await page.route('**/api/apply-deck/5/decision', r => {
      saved.push(r.request().postDataJSON());
      return r.fulfill({json: {}});
    });
    let attempts = 0;
    await page.route('**/api/apply-deck/5/draft-answer', r => {
      expect(r.request().postDataJSON()).toEqual({field_id: 'story', version: 2, notes});
      return ++attempts === 1 ? r.fulfill({status: 409, json: {detail: 'Add a detail and retry.'}})
        : r.fulfill({json: {answer}});
    });

    await page.goto('/apply');
    await page.getByRole('button', {name: missing ? /Needs review · 1/ : /Application answers/}).click();
    const field = page.getByLabel(label);
    const draft = page.getByRole('button', {name: 'Draft with AI'});
    await expect(field).toBeVisible();
    await expect(draft).toHaveCount(0);
    await field.fill(notes);
    await draft.click();
    await expect(page.getByText('Add a detail and retry.')).toBeVisible();
    await expect(field).toHaveValue(notes);
    await draft.click();
    await expect(field).toHaveValue(answer);
    await page.getByRole('button', {name: 'Restore notes'}).click();
    await expect(field).toHaveValue(notes);
    await draft.click();
    await expect(field).toHaveValue(answer);
    expect(saved).toHaveLength(0);
    const edited = answer + ' I also tested it.';
    await field.fill(edited);
    await page.getByRole('button', {name: 'Save edits', exact: true}).click();
    await expect.poll(() => saved.length).toBe(1);
    expect(saved[0]).toMatchObject({action: 'save', edits: {story: edited}});
  });
}

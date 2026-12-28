import {expect, test} from '@playwright/test';
import type {Card} from '../../app/apply/state';

test('a required personal draft is visible until the applicant chooses', async ({page}) => {
  const card: Card = {
    finder_id: 1, version: 1, status: 'needs_you', reason: '',
    job: {company: 'Studio', title: 'Engineer', location: 'Remote', ats: 'greenhouse', url: 'https://job-boards.greenhouse.io/example/jobs/1'},
    form: {fields: [
      {id: 'experience', type: 'textarea', label: 'Recent experience', required: true, options: []},
      {id: 'check', type: 'single_select', label: 'Identity verification', required: true,
        options: [{value: '0', label: 'I decline'}, {value: '1', label: 'I agree'}]},
      {id: 'screen', type: 'boolean', label: 'Optional screening', required: false, options: []},
    ]},
    review_question_ids: ['experience', 'check', 'screen'],
    personal_choice_ids: ['check', 'screen'],
    answers: {
      experience: {source: 'review draft', value: 'Built a dashboard.', needs_review: true, reason: ''},
      check: {source: 'review draft', value: '0', needs_review: true, reason: 'Review this check.'},
      screen: {source: 'standing rule', value: 'Yes', needs_review: true, reason: ''},
    },
  };
  await page.route('**/api/apply-deck/version', route => route.fulfill({json: {version: '1'}}));
  await page.route('**/api/apply-deck', route => route.fulfill({json: {
    version: '1', cards: [card], counts: {}, cost_usd: 0, unprepared: 0, submit_enabled: false,
  }}));
  await page.goto('/apply');
  await page.getByRole('button', {name: /Needs review/}).click();
  const approval = page.getByRole('button', {name: 'Yes — Dry run', exact: true});
  const draft = page.getByText(/Suggested answer/);
  await expect(draft).toHaveText('Suggested answer · I decline');
  await expect(page.getByLabel('Optional screening')).toHaveValue('');
  const questions = page.getByRole('heading', {name: /Identity verification|Recent experience/});
  await expect(questions).toHaveText([/Identity verification/, /Recent experience/]);
  const choice = page.getByLabel('Identity verification');
  await expect(choice).toHaveValue('');
  await expect(approval).toBeDisabled();
  await choice.selectOption('0');
  await expect(questions).toHaveText([/Identity verification/, /Recent experience/]);
  await expect(draft).toHaveCount(0);
  await expect(approval).toBeEnabled();
});

test('highlighted proposals can be approved unchanged and a missing attachment explains what to add', async ({page}) => {
  const card: Card = {
    finder_id: 1, version: 1, status: 'needs_you', reason: '',
    job: {company: 'Studio', title: 'Engineer', location: 'Remote', ats: 'greenhouse', url: 'https://job-boards.greenhouse.io/example/jobs/1'},
    form: {fields: [
      {id: 'title', type: 'text', label: 'Most recent job title', required: true, options: []},
      {id: 'past', type: 'boolean', label: 'Have you worked here before?', required: true, options: []},
      {id: 'video', type: 'file', label: 'Video introduction', required: false, options: []},
      {id: 'grades', type: 'file', label: 'Academic record', required: true, options: []},
      {id: 'writing', type: 'file', label: 'Example of written work', required: true, options: []},
    ]},
    review_question_ids: ['title', 'past', 'grades', 'video', 'writing'],
    answers: {
      title: {source: 'work history proposal', value: 'Engineer', needs_review: true, reason: 'Check your title.'},
      past: {source: 'standing rule', value: 'No', needs_review: true, reason: 'Review prior employment.'},
      video: {source: 'recording required', value: null, needs_review: true, reason: 'Attach your recording on the employer form.'},
      grades: {source: '', value: null, needs_review: true, reason: 'Attach your official transcript.'},
      writing: {source: 'document', value: 'writing_sample', needs_review: true, reason: 'Review the sample.'},
    },
  };
  const decisions: object[] = [];
  await page.route('**/api/apply-deck/version', route => route.fulfill({json: {version: '1'}}));
  await page.route('**/api/apply-deck', route => route.fulfill({json: {
    version: '1', cards: [card], counts: {}, cost_usd: 0, unprepared: 0, submit_enabled: false,
  }}));
  await page.route('**/api/apply-deck/1/attachment?field=grades', route => route.fulfill({json:{token:'file1'}}));
  await page.route('**/api/apply-deck/1/decision', route => {
    decisions.push(route.request().postDataJSON());
    return route.fulfill({json: {status: 'filling'}});
  });
  await page.goto('/apply');
  const apply = page.getByRole('button', {name:'Yes — Dry run', exact: true});
  await page.getByRole('button', {name:/Needs review · 5/}).click();
  await expect(apply).toBeDisabled();
  await expect(page.getByText('Attach your official transcript.')).toBeVisible();
  await expect(page.getByText('Attach your recording on the employer form.')).toBeVisible();
  await expect(page.getByLabel('Video introduction')).toHaveCount(0);
  await expect(page.getByText('Writing sample · PDF generated on approval')).toBeVisible();
  await expect(page.getByRole('combobox', {name: 'Have you worked here before?'})).toHaveValue('No');
  await page.getByLabel('Academic record').setInputFiles({name:'grades.pdf', mimeType:'application/pdf', buffer:Buffer.from('mock')});
  await expect(apply).toBeEnabled();
  await expect(page.locator('[data-review=true]')).toHaveCount(4);
  await page.getByRole('textbox', {name: 'Most recent job title'}).fill('Designer');
  await expect(page.getByRole('button', {name:/Needs review · 3/})).toBeVisible();
  await apply.click();
  await expect.poll(() => decisions).toMatchObject([{
    action: 'accept', anyway: false, edits: {title: 'Designer', grades:'file1'},
    reviewed_answers: {title: 'Engineer', past: 'No', grades: null, video: null, writing:'writing_sample'},
  }]);
});

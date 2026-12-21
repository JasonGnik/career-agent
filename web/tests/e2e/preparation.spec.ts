import {expect, test} from '@playwright/test';

test('retry one or all failed preparations without approving or bypassing backoff', async ({page}) => {
  const pipeline = [
    {finder_id:1, reason:'Prepare stopped (ValidationError).'},
    {finder_id:2, reason:'Ashby application form request returned HTTP 429.'},
    {finder_id:3, reason:'The employer reported an upload or resume parsing failure.'},
    {finder_id:4, reason:'', retry_at:'2030-01-01T00:00:00Z'},
  ].map(row => ({...row, job:{company:'Studio', title:'Role ' + row.finder_id},
    status:row.retry_at ? 'preparing' : 'needs_manual', can_retry_preparation:!row.retry_at}));
  const posts: string[] = [];
  await page.route('**/api/apply-deck**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/apply-deck') return route.fulfill({json:{cards:[], counts:{}, pipeline, submit_enabled:true}});
    if (route.request().method() === 'POST') {
      posts.push(path);
      const item = pipeline.find(row => path === '/api/apply-deck/' + row.finder_id + '/retry');
      if (!item || item.finder_id === 2) return route.fulfill({status:409, json:{detail:'Job unavailable.'}});
      item.status = 'preparing';
      item.can_retry_preparation = false;
    }
    return route.fulfill({json:{}});
  });
  await page.goto('/apply');
  await expect(page.getByText(/Retrying 1 form automatically/)).toBeVisible();
  await page.getByText(/3 forms couldn’t be prepared/).click();
  await expect(page.getByText(/couldn’t read the application form/)).toBeVisible();
  await page.getByRole('button', {name:'Retry', exact:true}).first().click();
  await expect(page.getByText(/Queued 1 form for review/)).toBeVisible();
  await page.getByRole('button', {name:'Retry all'}).click();
  await expect(page.getByText(/Queued 1 of 2/)).toBeVisible();
  await expect(page.getByText(/The job board limited requests. Try again later/)).toBeVisible();
  expect(posts).toEqual([1, 2, 3].map(id => '/api/apply-deck/' + id + '/retry'));
});

import { expect, test } from '@playwright/test';
import { mockWorkspace } from '../fixtures/workspace';

test('a stretch card explains its evidence and gaps', async ({ page }) => {
  await mockWorkspace(page, { order: ['stretch'] });
  await page.goto('/review');
  await expect(page.getByText('Stretch', { exact: true })).toBeVisible();
  await expect(page.getByText('On-site rollout experience overlaps.')).toBeVisible();
  await page.getByText('Overlap and gaps').click();
  const evidence = page.locator('details[open]').filter({ hasText: 'Profile evidence' });
  await expect(evidence).toContainText('resume-fact-1');
  await expect(evidence).toContainText('Led on-site installation with customer staff.');
  await expect(evidence.getByRole('link', { name: 'Original resume' })).toBeVisible();
  await expect(evidence).toContainText('Owning a full implementation independently');
});

test('three explicit A presses approve only the three pinned PR1 drafts', async ({ page }) => {
  const { cards, approvals, writes } = await mockWorkspace(page, { order: ['clear', 'resume', 'job'] });
  let queueReads = 0;
  page.on('request', request => {
    if (new URL(request.url()).pathname === '/api/review-packets') queueReads++;
  });
  await page.goto('/review');
  await expect(page.getByRole('article')).toBeVisible();
  const initialReads = queueReads;

  for (const [index, card] of cards.entries()) {
    await expect(page.getByRole('heading', { name: card.title, exact: true })).toBeVisible();
    await expect(page.getByRole('article')).toContainText((index + 1) + ' of ' + cards.length);
    expect(approvals).toHaveLength(index);
    await page.keyboard.press('a');
  }

  await expect(page.getByRole('heading', { name: 'Queue clear.' })).toBeVisible();
  await expect(page.getByText('SENT', { exact: true })).toBeVisible();
  expect(queueReads).toBeGreaterThan(initialReads);
  expect(approvals).toEqual(cards.map(card => ({
    id: card.id, body: { job_id: card.job_id, draft_version: card.draft_version },
  })));
  expect(writes).toEqual(cards.map(card => '/api/applications/' + encodeURIComponent(card.id) + '/approve'));
});

test('packet focus opens its diff and a clean packet starts collapsed', async ({ page }) => {
  await mockWorkspace(page, { order: ['resume', 'clear'] });
  await page.goto('/review');
  const resume = page.getByRole('button', { name: 'Resume', exact: true });
  await expect(resume).toHaveAttribute('aria-expanded', 'true');
  const diff = page.getByRole('region', { name: 'Resume', exact: true });
  await expect(diff.getByRole('heading', { name: /lines? (?:changed|rewritten) for this role/i })).toBeVisible();
  await expect(diff.locator('ins').first()).toBeVisible();
  await expect(diff.locator('del').first()).toBeVisible();
  const map = diff.getByText(/Base resume requirement map/);
  await expect(map).toContainText('1 evidenced');
  await map.click();
  await expect(diff.getByText('Model assessment · required · evidenced')).toBeVisible();
  await expect(diff.getByText('Line verdict · supported')).toBeVisible();
  const context = diff.locator('details.rv-unchanged').first();
  await expect(context).not.toHaveAttribute('open', '');
  await context.locator(':scope > summary').click();
  await expect(context.locator('li').first()).toBeVisible();
  await expect(context.locator('details')).toHaveCount(0);
  await expect(context.getByRole('link', { name: 'Original resume' }).first()).toBeVisible();
  const evidence = diff.getByRole('button', { name: 'Evidence', exact: true });
  await expect(evidence).toHaveAttribute('aria-expanded', 'false');
  await evidence.click();
  await expect(diff.locator('.rv-line-quotes').getByText('resume-fact-2')).toBeVisible();
  await expect(diff.locator('.rv-change blockquote').first()).toBeVisible();

  await page.keyboard.press('s');
  await expect(page.getByText('All clear, press A')).toBeVisible();
  await expect(page.getByRole('group', { name: 'Packet sections' }).getByRole('button', { expanded: true })).toHaveCount(0);
  await expect(page.locator('#packet-section')).toBeHidden();
});

test('arrows move focus and expand pills, Escape closes and E reopens the focused section', async ({ page }) => {
  const { writes } = await mockWorkspace(page, { order: ['job'] });
  await page.goto('/review');
  const job = page.getByRole('button', { name: 'Job', exact: true });
  await expect(job).toHaveAttribute('aria-expanded', 'true');
  const posting = page.getByRole('link', { name: 'Open the posting' });
  await expect(posting).toHaveAttribute('target', '_blank');
  await expect(posting).toHaveAttribute('rel', 'noopener noreferrer');
  await page.keyboard.press('ArrowLeft');
  const answers = page.getByRole('button', { name: 'Form answers' });
  await expect(answers).toBeFocused();
  await expect(answers).toHaveAttribute('aria-expanded', 'true');
  await page.keyboard.press('ArrowRight');
  await expect(job).toBeFocused();
  await page.keyboard.press('ArrowRight');
  await expect(page.getByRole('button', { name: 'Resume', exact: true })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(page.locator('#packet-section')).toBeHidden();
  await page.keyboard.press('e');
  await expect(page.getByRole('button', { name: 'Resume', exact: true })).toBeFocused();
  await expect(page.getByRole('region', { name: 'Resume', exact: true })).toBeVisible();
  expect(writes).toEqual([]);
});

test('a packet without a matching prepared form can be inspected, skipped and revisited', async ({ page }) => {
  const { writes } = await mockWorkspace(page, { order: ['clear'], unpinned: true });
  await page.goto('/review');
  await expect(page.getByRole('button', { name: 'Approve', exact: true })).toBeDisabled();
  await page.keyboard.press('a');
  await expect(page.getByText(/Preview only/)).toBeVisible();
  await expect(page.getByText('All clear, press A')).toHaveCount(0);
  await page.keyboard.press('s');
  await expect(page.getByRole('heading', { name: 'Saved for later.' })).toBeVisible();
  await page.getByRole('button', { name: 'Revisit queue' }).click();
  await expect(page.getByText(/Preview only/)).toBeVisible();
  expect(writes).toEqual([]);
});

test('a pending approval blocks competing shortcuts and repeated clicks', async ({ page }) => {
  const { approvals, cards } = await mockWorkspace(page, { order: ['clear', 'resume'] });
  let resume!: () => void;
  const held = new Promise<void>(resolve => { resume = resolve; });
  await page.route('**/applications/*/approve', async route => { await held; await route.fallback(); });
  await page.goto('/review');
  const approve = page.getByRole('button', { name: 'Approve', exact: true });
  await expect(approve).toBeEnabled();
  await page.keyboard.press('Control+a');
  await expect(approve).toBeEnabled();
  await approve.click();
  try {
    await expect(page.getByRole('button', { name: 'Approving…' })).toBeDisabled();
    await page.keyboard.press('s');
    await page.keyboard.press('a');
    await expect(page.getByRole('heading', { name: cards[0].title })).toBeVisible();
  } finally { resume(); }
  await expect(page.getByRole('heading', { name: cards[1].title })).toBeVisible();
  expect(approvals).toHaveLength(1);
});

test('reduced motion keeps approval usable and hides celebration confetti', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await mockWorkspace(page, { order: ['clear'] });
  await page.goto('/review');
  await expect(page.getByText('All clear, press A')).toBeVisible();
  await page.keyboard.press('a');
  await expect(page.getByRole('heading', { name: 'Queue clear.' })).toBeVisible();
  await expect(page.locator('.confetti')).toHaveCSS('display', 'none');
  await expect(page.getByRole('link', { name: 'Open the tracker' })).toBeVisible();
});

test('a rejected draft version keeps the card on screen and requires rereading before retry', async ({ page }) => {
  const { cards } = await mockWorkspace(page, { order: ['clear'] });
  let attempts = 0;
  await page.route('**/applications/*/approve', route => {
    attempts++;
    return route.fulfill({ status: 409, json: { detail: 'Draft changed or is not ready for review' } });
  });
  await page.goto('/review');
  await page.getByRole('button', { name: 'Approve', exact: true }).click();
  await expect(page.getByRole('main').getByRole('alert')).toContainText('Draft changed');
  await expect(page.getByRole('heading', { name: cards[0].title })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Approve', exact: true })).toBeDisabled();
  await page.keyboard.press('a');
  expect(attempts).toEqual(1);
  await page.getByRole('button', { name: 'Reload queue' }).click();
  await expect(page.getByRole('button', { name: 'Approve', exact: true })).toBeEnabled();
});

test('employer verification stays visible and cannot trigger another approval after reload', async ({ page }) => {
  const { approvals, writes } = await mockWorkspace(page, { order: ['clear'], uncertain: true });
  await page.goto('/review');
  await page.getByRole('button', { name: 'Approve', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('Complete employer verification');
  await expect(page.getByText('SENT', { exact: true })).toHaveCount(0);
  await page.keyboard.press('a');
  await page.reload();
  await expect(page.getByText('Complete verification on the employer form.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Approve', exact: true })).toBeDisabled();
  await page.keyboard.press('a');
  expect(approvals).toHaveLength(1);
  expect(writes).toHaveLength(1);
});

test('one unreadable packet leaves the rest of the queue available', async ({ page }) => {
  const { cards, writes } = await mockWorkspace(page);
  let reads = 0;
  await page.route('**/jobs/*/review-packet', route => {
    if (decodeURIComponent(route.request().url()).includes('/' + cards[1].job_id + '/')) {
      reads++;
      return route.fulfill({ status: 409, json: { detail: 'Review packet failed its content check' } });
    }
    return route.fallback();
  });
  await page.goto('/review');
  await expect(page.getByText('All clear, press A')).toBeVisible();
  expect(reads).toBe(0);
  await page.keyboard.press('s');
  await expect(page.getByRole('main').getByRole('alert')).toContainText('content check');
  await page.getByRole('button', { name: 'Skip this packet' }).click();
  await expect(page.getByRole('heading', { name: cards[2].title })).toBeVisible();
  expect(writes).toEqual([]);
});

test('inline feedback checks a cover sentence, disables approval, and reverts its wording', async ({ page }) => {
  const { packets, approvals } = await mockWorkspace(page, { order: ['clear'] });
  const base = packets[0];
  const target = { document: 'cover', index: 1 };
  const before = base.cover_letter.sentences[1].text;
  const after = 'I helped roll out a scheduling tool.';
  const version = '1'.repeat(64);
  const stamp = '2026-11-20T15:00:00Z';
  const next = structuredClone(base);
  next.feedback_base = base.draft_version;
  next.draft_version = version;
  const revised = next.cover_letter.sentences[1];
  revised.text = after;
  revised.claims = [{ ...revised.claims[0], text: after }];
  next.cover_letter.paragraphs[1] = after;
  next.cover_letter.text = next.cover_letter.paragraphs.join('\n\n');
  const change = { ...target, before, after, claims: revised.claims, fact_ids: revised.fact_ids, cost_usd: .01, reason: '', verdict: 'accepted' };
  const feedback = { id: 'edit-1', scope: 'document', target, instruction: 'More technical', base_version: base.draft_version,
    previous_version: base.draft_version, version, timestamp: stamp, verdict: 'accepted', changes: [change], cost_usd: .01 };
  let release!: () => void;
  const checking = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/review-packets/*/feedback', async route => {
    expect(route.request().postDataJSON()).toEqual({ target, scope: 'document', instruction: 'More technical', expected_version: base.draft_version });
    await checking;
    await route.fulfill({ json: { packet: next, feedback } });
  });
  await page.route('**/review-packets/*/revert', async route => {
    expect(route.request().postDataJSON()).toEqual({ target, version: base.draft_version, expected_version: version });
    const restored = { ...base, feedback_base: base.draft_version, draft_version: '2'.repeat(64) };
    await route.fulfill({ json: { packet: restored, feedback: { ...feedback, id: 'revert-2',
      instruction: 'Revert', scope: 'line', verdict: 'reverted', previous_version: version, version: restored.draft_version,
      changes: [{ ...change, before: after, after: before, verdict: 'reverted' }] } } });
  });
  await page.goto('/review');
  await page.getByRole('button', { name: 'Cover letter', exact: true }).click();
  await page.getByRole('button', { name: 'Edit cover sentence 2' }).click();
  await expect(page.getByRole('textbox', { name: 'Change this sentence' })).toBeFocused();
  await page.keyboard.type('s');
  await expect(page.getByRole('textbox')).toHaveValue('s');
  await page.getByRole('button', { name: 'More technical' }).click();
  await page.getByLabel('Apply across the letter').check();
  await page.getByRole('button', { name: 'Revise', exact: true }).click();
  await expect(page.getByText('Checking revision…')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Approve', exact: true })).toBeDisabled();
  release();
  await expect(page.getByText('Accepted', { exact: true })).toBeVisible();
  await expect(page.locator('.rv-unit-diff del')).toHaveText(before);
  await expect(page.locator('.rv-unit-diff ins')).toHaveText(after);
  await page.getByRole('button', { name: 'Revert to before this change' }).click();
  await expect(page.getByText('Reverted', { exact: true })).toBeVisible();
  await expect(page.locator('.rv-unit-diff ins').first()).toHaveText(before);
  await expect(page.getByRole('button', { name: 'Approve', exact: true })).toBeDisabled();
  expect(approvals).toEqual([]);
});

test('a cover sentence exposes its verdict and source quote', async ({ page }) => {
  await mockWorkspace(page, { order: ['clear'] });
  await page.goto('/review');
  await page.getByRole('button', { name: 'Cover letter', exact: true }).click();
  const letter = page.getByRole('region', { name: 'Cover letter' });
  await letter.getByText(/Sentence checks/).click();
  await letter.getByText('Sentence 2 · supported').click();
  await expect(letter.getByRole('link', { name: 'Original resume' })).toBeVisible();
});

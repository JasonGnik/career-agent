import assert from 'node:assert/strict';
import test from 'node:test';
import type { PacketAnswer, ResumeChange, ReviewPacket } from '../../app/types';
import { deriveReviewStatus } from '../../app/review/status';

const line: ResumeChange = { status: 'reworded', section: 'Experience', before: 'Used SQL', after: 'Utilized SQL',
  old_index: 0, new_index: 0, fact_ids: [], claims: [], flags: [], grounded: true, keywords_hit: [] };
function clean() {
  return {
    form: { ats: 'ashby', board: 'sample', job_id: 'sample', title: 'Engineer', apply_url: 'https://example.test/apply',
      source_url: 'https://example.test/job', country: '', locations: [], fields: [] },
    review_focus: null, review_focus_reason: 'No section needs priority review.',
    answers: {}, answer_coverage: { required_fields: 0, answered_required: 0, field_coverage: 1 },
    resume: { base_lines: [], lines: [], diff: [line], keywords: {}, missing_keywords: [], flags: [],
      coverage: { before: 1, after: 1 }, summary: { reworded: 1, reordered: 0, dropped: 0, added: 0, unchanged: 0 } },
    cover_letter: { text: '', paragraphs: [], sentences: [], flags: [] },
    criteria: { met: 0, total: 1, items: [{ criterion: 'location', status: 'unknown', detail: 'No location posted.', job_evidence: null }] },
  } satisfies Partial<ReviewPacket>;
}
const blank: PacketAnswer = { label: 'Resume text', source: '', required: false, alternative_group: '',
  value: null, confidence: 0, needs_review: true, reason: '', evidence: [] };

test('a small diff, unknown criterion and optional blanks leave a clean card collapsed', () => {
  const status = deriveReviewStatus({ ...clean(), answers: { note: blank } });
  assert.equal(status.focus, null);
  assert.equal(status.flag, null);
  assert.ok(Object.values(status.needsReview).every(value => !value));
});

test('the pinned focus opens first while each section shows its own review status', () => {
  const p = clean();
  const status = deriveReviewStatus({ ...p, review_focus: 'job', review_focus_reason: 'Travel exceeds your limit.',
    resume: { ...p.resume, flags: ['Source changed.'] },
    cover_letter: { ...p.cover_letter, flags: ['Check this claim.'] }, form: null, answer_coverage: null,
    criteria: { met: 0, total: 1, items: [{ criterion: 'travel', status: 'miss', detail: 'Travel exceeds your limit.', job_evidence: '30%' }] } });
  assert.equal(status.focus, 'job');
  assert.equal(status.flag, 'Travel exceeds your limit.');
  assert.ok(Object.values(status.needsReview).every(Boolean));
});

test('three changed lines merit inspection but are not a grounding flag', () => {
  const p = clean();
  const status = deriveReviewStatus({ ...p, resume: { ...p.resume, diff: [line, { ...line, status: 'added' }, { ...line, status: 'reordered' }] } });
  assert.equal(status.focus, 'resume');
  assert.equal(status.flag, null);
});

test('review_focus alone can open a short highlighted diff', () => {
  const status = deriveReviewStatus({ ...clean(), review_focus: 'resume', review_focus_reason: 'Compare the change.' });
  assert.equal(status.focus, 'resume');
  assert.equal(status.needsReview.resume, true);
});

test('a supported required alternative satisfies the group while weak suggestions stay flagged', () => {
  const group = { ...blank, required: true, alternative_group: 'resume' };
  const answers = {
    transcript: group, file: { ...group, value: 'resume.pdf', needs_review: false, confidence: 0.8 },
    weak: { ...blank, needs_review: false, value: 'Possibly', confidence: 0.79 },
    empty: { ...blank, required: true },
  };
  const status = deriveReviewStatus({ ...clean(), answers });
  assert.deepEqual([...status.flaggedAnswers], ['weak', 'empty']);
  assert.equal(status.focus, 'answers');
});

test('incomplete coverage and unavailable forms each select answers', () => {
  assert.equal(deriveReviewStatus({ ...clean(), answer_coverage: { required_fields: 2, answered_required: 1, field_coverage: 0.5 } }).focus, 'answers');
  assert.equal(deriveReviewStatus({ ...clean(), form: null, answer_coverage: null }).focus, 'answers');
});

test('unverified lines and sentences retain evidence warnings without a packet focus', () => {
  const p = clean();
  const flagged = { ...line, grounded: false };
  assert.equal(deriveReviewStatus({ ...p, resume: { ...p.resume, diff: [flagged] } }).focus, 'resume');
  assert.equal(deriveReviewStatus({ ...p, cover_letter: { ...p.cover_letter,
    sentences: [{ ...flagged, text: 'Claim', paragraph_index: 0, kind: 'qualification' }] } }).focus, 'cover_letter');
});

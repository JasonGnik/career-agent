import assert from 'node:assert/strict';
import test from 'node:test';
import type { ApplicationReview, PacketHead } from '../../app/types';
import { matchReview } from '../../app/api';

const head: PacketHead = { job_id: 'sample', packet_version: 'material-hash', attempt_status: null };
const packet = { job_id: head.job_id, draft_version: head.packet_version };
const form: ApplicationReview = {
  job_id: head.job_id, job: { title: 'Engineer', company: 'Sample Co' },
  application_id: 'app:sample', draft_version: 'prepared-form-hash', packet_version: head.packet_version,
  page_url: 'https://example.test/engineer', fields: [], attachments: [], model_assessments: [],
  resume_name: 'resume.pdf', resume_text: '', approval_pending: false,
};

test('approval uses the prepared employer draft for the same job and selected materials', () => {
  assert.equal(matchReview(head, packet, form), form);
  assert.notEqual(form.draft_version, packet.draft_version);
  assert.equal(matchReview(head, packet, { ...form, job_id: 'another' }), null);
  assert.equal(matchReview(head, packet, { ...form, packet_version: undefined }), null);
  assert.equal(matchReview(head, packet, { ...form, draft_version: '' }), null);
});

test('packet replacement or a recorded attempt leaves the materials read-only', () => {
  assert.equal(matchReview(head, { ...packet, draft_version: 'new-head' }, form), null);
  assert.equal(matchReview(head, packet, { ...form, packet_version: 'old-head' }), null);
  assert.equal(matchReview({ ...head, attempt_status: 'verification_pending' }, packet, form), null);
});

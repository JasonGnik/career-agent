import assert from 'node:assert/strict';
import test from 'node:test';
import { displayAnswer, profileQueue } from '../../app/interview/queue';

function field(id: string, answer: string) {
  return { id, answer, type: id === 'phone' ? 'phone' : 'text', question: id, fact_id: null };
}

test('interview keeps unanswered fields in order and lists saved answers without policy defaults', () => {
  const name = field('legal_name', 'Ada Example');
  const email = field('email', '  ');
  const phone = field('phone', '312-555-0123');
  const city = field('city', '');
  const salary = field('salary_floor', '0');
  const queue = profileQueue([name, email, phone, city, salary,
    field('daily_apply_cap', '10'), field('autonomy_level', 'approve_every')]);
  assert.deepEqual(queue, { pending: [email, city], saved: [name, phone, salary] });
});

test('a saved phone shows only the last four digits and keeps its original editable value', () => {
  const phone = field('phone', '+1 (312) 555-0123');
  assert.equal(displayAnswer(phone), '••• ••• 0123');
  assert.equal(phone.answer, '+1 (312) 555-0123');
  assert.equal(displayAnswer(field('phone', '123')), '••• ••• ••••');
});

test('suggested answers require confirmation and conflicts and declines stay out of the queue', () => {
  const suggestion = { ...field('city', 'Chicago'), resolution: 'confirm' as const };
  const queue = profileQueue([suggestion,
    { ...field('phone', ''), resolution: 'declined' },
    { ...field('locations', ''), resolution: 'conflict' }]);
  assert.deepEqual(queue, { pending: [suggestion], saved: [] });
});

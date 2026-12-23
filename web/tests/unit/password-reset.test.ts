import assert from 'node:assert/strict';
import test from 'node:test';
import { resetCredentials } from '../../app/password-reset';

const name = 'alex@example.test';

function reset(code: string, password = 'sample reset') {
  const form = new FormData();
  form.set('code', code);
  form.set('password', password);
  return resetCredentials(name, form);
}

test('a pasted code keeps leading zeros and the password keeps spaces', () => {
  const password = '  sample reset  ';
  assert.deepEqual(reset(' 012 345\n', password), { name, code: '012345', password });
  assert.deepEqual(reset('01234567'), { name, code: '01234567', password: 'sample reset' });
});

test('incomplete or nonnumeric codes ask for the email code', () => {
  for (const code of ['', '12345', '12345x', '01234567890']) {
    assert.equal(reset(code).field, 'code');
  }
});

test('the 12-character minimum counts Unicode characters like the gateway', () => {
  assert.equal(reset('123456', '😀'.repeat(11)).field, 'password');
  assert.equal(reset('123456', '😀'.repeat(12)).password, '😀'.repeat(12));
});

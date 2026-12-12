import type { Field } from './reply';

export function profileQueue(questions: Field[]) {
  const saved: Field[] = [];
  const pending: Field[] = [];
  for (const field of questions) {
    if (field.id === 'daily_apply_cap' || field.id === 'autonomy_level') continue;
    if (field.answer.trim()) saved.push(field);
    else pending.push(field);
  }
  return { saved, pending };
}

export function displayAnswer(field: Field) {
  if (field.type !== 'phone') return field.answer;
  const digits = field.answer.replace(/\D/g, '');
  return digits.length > 4 ? '••• ••• ' + digits.slice(-4) : '••• ••• ••••';
}

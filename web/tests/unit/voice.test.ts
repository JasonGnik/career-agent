import assert from 'node:assert/strict';
import test from 'node:test';
import { ask, splitName, type Capture } from '../../app/interview/voice';

function interview(id = 'legal_name') {
  const controller = new AbortController();
  const states: Capture[] = [];
  const effects: string[] = [];
  class Question {
    constructor(public text: string) {}
    onend!: () => void;
    onerror!: () => void;
  }
  let question!: Question;
  class Microphone {
    onresult!: (event: unknown) => void;
    onerror!: () => void;
    onend!: () => void;
    start() { mic = this; effects.push('listening'); }
    abort() { effects.push('aborted'); this.onend(); }
  }
  let mic!: Microphone;
  const browser = {
    navigator: { language: 'en' },
    webkitSpeechRecognition: Microphone,
    SpeechSynthesisUtterance: Question,
    speechSynthesis: {
      speak(value: Question) { question = value; effects.push(value.text); },
      cancel() { effects.push('cancelled'); question.onerror(); },
    },
  };
  ask(browser as unknown as typeof window,
    { id, type: 'text', question: 'Your name?', answer: '', fact_id: null },
    controller.signal, state => states.push(state));
  return {
    effects, states, question, end: () => controller.abort(),
    deny: () => mic.onerror(),
    hear(transcript: unknown, isFinal = true) {
      mic.onresult({ results: [Object.assign([{ transcript }], { isFinal })] });
    },
  };
}

test('reads the visible prompt and takes just the first final note verbatim', () => {
  const call = interview();
  assert.deepEqual(call.effects, ['Your name?']);
  call.question.onend();
  call.question.onend();
  call.hear('Ada', false);
  call.hear('Ada  de Silva');
  call.hear('Late Result');
  call.deny();
  assert.deepEqual(call.states, [
    { phase: 'speaking' }, { phase: 'listening' }, { phase: 'review', note: 'Ada  de Silva' },
  ]);
  assert.deepEqual(splitName('Ada  de Silva'), { first: 'Ada', last: 'de Silva' });
  assert.deepEqual(call.effects, ['Your name?', 'listening', 'cancelled', 'aborted']);
});

test('ending while speaking or listening invalidates late browser callbacks', () => {
  const prompt = interview();
  prompt.end();
  prompt.question.onend();
  assert.deepEqual(prompt.effects, ['Your name?', 'cancelled']);
  const call = interview('city');
  call.question.onend();
  call.end();
  call.hear('Chicago');
  assert.deepEqual(call.states, [{ phase: 'speaking' }, { phase: 'listening' }]);
  assert.equal(call.effects.at(-1), 'aborted');
});

test('denial and invalid input stop the microphone and offer typing', () => {
  for (const value of [null, '', '   ', 'Single', 42, 'Ada X'.repeat(801), 'A\nB']) {
    const call = interview();
    call.question.onend();
    if (value === null) call.deny();
    else call.hear(value);
    call.hear('Late Answer');
    const last = call.states.at(-1);
    assert.ok(last?.phase === 'idle' && last.message.includes('type'));
    assert.equal(call.effects.at(-1), 'aborted');
  }
});

test('policy, eligibility and unknown fields stay manual even if labeled text', () => {
  for (const id of ['email', 'phone', 'work_authorization', 'sponsorship', 'start_date', 'daily_apply_cap', 'autonomy_level', 'attestation']) {
    assert.deepEqual(interview(id).effects, []);
  }
});

test('preview keeps Unicode spelling and spacing after the first separator run', () => {
  for (const [note, first, last] of [
    ['  Jose\u0301\u00a0\u3000de  la\u202fCruz  ', 'Jose\u0301', 'de  la\u202fCruz'],
    ['李\u3000王小明', '李', '王小明'],
    ['آمنة بن علي', 'آمنة', 'بن علي'],
    ['𠮷田 O’Neill-Smith', '𠮷田', 'O’Neill-Smith'],
  ]) {
    assert.deepEqual(splitName(note), { first, last });
    const call = interview();
    call.question.onend();
    call.hear(note);
    assert.deepEqual(call.states.at(-1), { phase: 'review', note });
  }
});

test('invisible characters cannot change the split or reach voice confirmation', () => {
  for (const char of ['\u0085', '\ufeff', '\u001c', '\u001f', '\t', '\n', '\u2028', '\u2029',
    '\u200b', '\u200d', '\u2060', '\u202e', '\u034f', '\u3164', '\u2800', '\ud800']) {
    for (const note of [char + 'Ada Lee', 'Ada' + char + 'de Silva', 'Ada de' + char + ' Silva', 'Ada Lee' + char]) {
      assert.equal(splitName(note), null);
      const call = interview();
      call.question.onend();
      call.hear(note);
      const result = call.states.at(-1);
      assert.ok(result?.phase === 'idle' && /unsupported/i.test(result.message) && result.message.includes('type'));
    }
  }
});

test('both names need letters and must not be onboarding decline responses', () => {
  for (const note of ['Ada', 'Ada ---', '123 Lee', 'Ada None', 'Skip Lee', 'Ada prefer not to answer']) {
    assert.equal(splitName(note), null);
  }
});

test('the name limit counts Unicode code points without truncating a surname', () => {
  const last = '𠮷'.repeat(3998);
  assert.deepEqual(splitName('A ' + last), { first: 'A', last });
  assert.equal(splitName('A ' + last + '田'), null);
});

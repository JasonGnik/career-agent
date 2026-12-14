import type { SpeechWindow } from './dictate';
import type { Field } from './reply';

export function voiceAllowed(field: Field) {
  return field.type === 'text' && (field.id === 'legal_name' || field.id === 'city');
}

const unsupported = /[\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}\p{Default_Ignorable_Code_Point}\u2800]/u;
const declined = /^(?:none|skip|decline|decline to answer|prefer not to answer)$/iu;

export function splitName(text: string) {
  if (unsupported.test(text) || Array.from(text).length > 4000) return null;
  // With controls and line breaks excluded, Python's strip and split use only space separators.
  const match = /^(\P{Zs}+)\p{Zs}+(.+)$/u.exec(text.trim());
  if (!match) return null;
  const [, first, last] = match;
  if (!/\p{L}/u.test(first) || !/\p{L}/u.test(last) || declined.test(first) || declined.test(last)) return null;
  return { first, last };
}

export function nameError(text: string) {
  if (unsupported.test(text)) return 'Unsupported character in your name. Remove invisible characters or line breaks and use spaces between names.';
  if (Array.from(text).length > 4000) return 'Please shorten your name to 4,000 characters.';
  return 'Enter both first and last names with letters. Responses like “skip” or “none” cannot be saved as names.';
}

export type Capture =
  | { phase: 'speaking' | 'listening' }
  | { phase: 'review'; note: string }
  | { phase: 'idle'; message: string };

export function ask(browser: SpeechWindow & typeof globalThis, field: Field, signal: AbortSignal,
  update: (state: Capture) => void) {
  if (signal.aborted || !voiceAllowed(field)) return;
  const Recognition = browser.SpeechRecognition ?? browser.webkitSpeechRecognition;
  const synth = browser.speechSynthesis;
  if (!Recognition || !synth || !browser.SpeechSynthesisUtterance) {
    update({ phase: 'idle', message: 'Voice is unavailable in this browser. Type your answer instead.' });
    return;
  }

  let phase: 'speaking' | 'listening' | 'finished' = 'speaking';
  let mic: InstanceType<typeof Recognition> | undefined;
  function finish(result?: Capture) {
    if (phase === 'finished') return;
    phase = 'finished';
    try { synth.cancel(); } catch {}
    try { mic?.abort(); } catch {}
    if (result && !signal.aborted) update(result);
  }
  const fail = () => finish({ phase: 'idle', message: 'Voice stopped. Check microphone permission or type your answer.' });
  signal.addEventListener('abort', () => finish(), { once: true });

  try {
    const question = new browser.SpeechSynthesisUtterance(field.question);
    question.onerror = () => { if (phase === 'speaking') fail(); };
    question.onend = () => {
      if (phase !== 'speaking') return;
      phase = 'listening';
      try {
        mic = new Recognition();
        mic.lang = browser.navigator.language;
        mic.continuous = false;
        mic.interimResults = false;
        mic.onerror = fail;
        mic.onend = fail;
        mic.onresult = event => {
          if (phase !== 'listening') return;
          const result = event?.results?.[0];
          if (result?.isFinal === false) return;
          const note = result?.[0]?.transcript;
          if (result?.isFinal !== true || typeof note !== 'string') {
            fail();
            return;
          }
          if (field.id === 'legal_name' && !splitName(note)) {
            finish({ phase: 'idle', message: nameError(note) + ' Start again or type your answer.' });
            return;
          }
          if (field.id === 'city' && (note.length > 4000 || /[\x00-\x1f\x7f]/.test(note) || !/\p{L}/u.test(note))) {
            finish({ phase: 'idle', message: 'No valid city heard. Start again or type your answer.' });
            return;
          }
          finish({ phase: 'review', note });
        };
        update({ phase: 'listening' });
        mic.start();
      } catch { fail(); }
    };
    update({ phase: 'speaking' });
    synth.speak(question);
  } catch { fail(); }
}

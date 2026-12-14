import { useLayoutEffect, useRef, useState } from 'react';
import { AudioLines } from 'lucide-react';
import type { Field } from './reply';
import { ask, nameError, splitName, voiceAllowed, type Capture } from './voice';

type State = Capture | { phase: 'saving'; field: Field };
const idle: State = { phase: 'idle', message: '' };

export function NamePreview({ answer }: { answer: string }) {
  const name = splitName(answer);
  if (!answer) return null;
  if (!name) return <p role="alert">{nameError(answer)}</p>;
  return <p className="name-preview" aria-live="polite">
    First name: <strong dir="auto">{name.first}</strong> · Last name: <strong dir="auto">{name.last}</strong>
  </p>;
}

export function useVoiceInterview(field: Field | undefined, busy: boolean, save: (answer: string) => void) {
  const [state, setState] = useState<State>(idle);
  const turn = useRef<AbortController | null>(null);

  function end() {
    turn.current?.abort();
    turn.current = null;
    setState(idle);
  }

  function start() {
    if (!field || busy || !voiceAllowed(field)) return;
    end();
    turn.current = new AbortController();
    ask(window, field, turn.current.signal, setState);
  }

  useLayoutEffect(() => {
    window.addEventListener('pagehide', end);
    window.addEventListener('popstate', end);
    window.addEventListener('hashchange', end);
    return () => {
      window.removeEventListener('pagehide', end);
      window.removeEventListener('popstate', end);
      window.removeEventListener('hashchange', end);
      turn.current?.abort();
    };
  }, []);

  useLayoutEffect(() => {
    if (state.phase !== 'saving' || busy) return;
    if (field && field.id !== state.field.id && voiceAllowed(field)) start();
    else end();
  }, [field, busy, state.phase]);

  function confirm() {
    if (!field || state.phase !== 'review' || !turn.current || busy) return;
    turn.current = null;
    setState({ phase: 'saving', field });
    save(state.note);
  }

  const active = state.phase !== 'idle';
  const controls = field && voiceAllowed(field) && <div className="voice-panel" role="group" aria-label="Voice interview">
    {!active && <small id="voice-consent">Voice interview covers name and city only.
      {field.id === 'legal_name' && ' If email or phone comes next, voice stops. Type those answers and restart voice at the city question.'}
      {' '}Start to hear the question and turn on your microphone.
      Your browser may send audio to its speech service. Only confirmed answers are saved. You can always type instead.</small>}
    <div role="status">
      {state.phase === 'idle' && state.message}
      {state.phase === 'speaking' && 'Speaking the question…'}
      {state.phase === 'listening' && 'Listening…'}
      {state.phase === 'saving' && 'Saving your answer…'}
      {state.phase === 'review' && <>
        Review your note before saving
        <p className="interview-bubble">{state.note}</p>
        {field.id === 'legal_name' && <NamePreview answer={state.note} />}
      </>}
    </div>
    <div className="voice-actions">
      {!active ? <button type="button" aria-describedby="voice-consent" disabled={busy} onClick={start}>
        <AudioLines size={16} aria-hidden /> Start voice interview
      </button> : <>
        {state.phase === 'review' && <>
          <button type="button" className="primary-button" disabled={busy} onClick={confirm}>Confirm answer</button>
          <button type="button" disabled={busy} onClick={start}>Retry</button>
        </>}
        <button type="button" onClick={end}>End interview</button>
      </>}
    </div>
  </div>;
  return { active, controls, end };
}

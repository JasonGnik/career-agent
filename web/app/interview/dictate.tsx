import { useEffect, useRef, useState } from 'react';
import { Mic, Square } from 'lucide-react';

type Speech = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: (event: { results: SpeechRecognitionResultList }) => void;
  onend: () => void;
  onerror: () => void;
  start: () => void;
  stop: () => void;
  abort: () => void;
};
export type SpeechWindow = Window & { SpeechRecognition?: new () => Speech; webkitSpeechRecognition?: new () => Speech };

export function useReadAloud(prompt: string, turn: number) {
  const [enabled, setEnabled] = useState(false);
  const [notice, setNotice] = useState('');
  const [spoken, setSpoken] = useState('');
  const key = turn + '/' + prompt;
  const speaking = enabled && !!prompt && key !== spoken;

  useEffect(() => {
    if (!speaking) return;
    const synth = window.speechSynthesis;
    const fail = () => {
      setEnabled(false);
      setNotice('Couldn’t read this question aloud. You can still dictate or type.');
    };
    if (!synth || !window.SpeechSynthesisUtterance) return fail();
    if (document.hidden) return setEnabled(false);
    const utterance = new SpeechSynthesisUtterance(prompt.replaceAll(' · ', '. '));
    utterance.lang = 'en-US';
    utterance.onend = () => setSpoken(key);
    utterance.onerror = fail;
    const hide = () => { if (document.hidden) setEnabled(false); };
    document.addEventListener('visibilitychange', hide);
    try { synth.speak(utterance); }
    catch { fail(); }
    return () => {
      document.removeEventListener('visibilitychange', hide);
      utterance.onend = utterance.onerror = null;
      synth.cancel();
    };
  }, [key, prompt, speaking]);

  function talkToMe(disabled: boolean) {
    return <>
      <label className="intake-hands-free">
        <input type="checkbox" checked={enabled} disabled={disabled} onChange={event => {
          setNotice('');
          setSpoken('');
          setEnabled(event.target.checked);
        }} /> Talk to me
      </label>
      {notice && <small className="dictate-notice" role="status">{notice}</small>}
    </>;
  }
  return { speaking, talkToMe };
}

export function useDictation(value: string, onChange: (value: string) => void, onSend?: (answer: string) => void, handsFree = false) {
  const speech = useRef<Pick<Speech, 'stop' | 'abort'> | null>(null);
  const [recording, setRecording] = useState(false);
  const [notice, setNotice] = useState('');

  useEffect(() => {
    const cancel = () => {
      const current = speech.current;
      speech.current = null;
      current?.abort();
    };
    const hide = () => {
      if (document.hidden) {
        cancel();
        setRecording(false);
      }
    };
    document.addEventListener('visibilitychange', hide);
    return () => {
      document.removeEventListener('visibilitychange', hide);
      cancel();
    };
  }, []);

  function toggle() {
    if (speech.current) {
      speech.current.stop();
      return;
    }
    const browser = window as SpeechWindow;
    const Recognition = browser.SpeechRecognition ?? browser.webkitSpeechRecognition;
    if (!Recognition) {
      setNotice('Dictation isn’t available in this browser. Type your answer instead.');
      return;
    }
    let timer: number | undefined;
    let stopped = false;
    let pending = '';
    const finish = (message = '') => {
      window.clearTimeout(timer);
      speech.current = null;
      setRecording(false);
      setNotice(message);
    };
    const fallback = 'Couldn’t hear you. Try again or type your answer.';
    try {
      const session = new Recognition();
      const controls = {
        stop() {
          stopped = true;
          window.clearTimeout(timer);
          session.stop();
        },
        abort() {
          window.clearTimeout(timer);
          session.abort();
        },
      };
      speech.current = controls;
      const complete = () => {
        if (speech.current !== controls) return;
        finish();
        if (pending && !stopped && !document.hidden) onSend?.(pending);
      };
      session.lang = navigator.language;
      session.continuous = true;
      session.interimResults = true;
      session.onresult = ({ results }) => {
        if (speech.current !== controls) return;
        window.clearTimeout(timer);
        pending = '';
        const transcript = Array.from(results, result => result[0].transcript.trim()).join(' ');
        const answer = [value, transcript].filter(Boolean).join(' ');
        const final = results[results.length - 1]?.isFinal;
        const command = onSend && final && answer.match(/\b(stop dictation|send answer|next)[.!?]?$/i);
        if (command && (handsFree || command[1].toLowerCase() !== 'next')) {
          const text = answer.slice(0, command.index).trim();
          onChange(text);
          if (command[1].toLowerCase() !== 'stop dictation') pending = text;
          complete();
          session.abort();
          return;
        }
        onChange(answer);
        if (handsFree && final && transcript.trim() && !stopped) {
          pending = answer;
          timer = window.setTimeout(() => {
            complete();
            session.abort();
          }, 2000);
        }
      };
      session.onend = complete;
      session.onerror = () => { if (speech.current === controls) finish(fallback); };
      setNotice('');
      setRecording(true);
      session.start();
    } catch {
      finish(fallback);
    }
  }

  function mic(label = 'Dictate', open?: () => void) {
    return <>
      <button className="dictate" type="button" aria-pressed={recording} onClick={() => { open?.(); toggle(); }}>
        {recording ? <Square size={14} aria-hidden /> : <Mic size={16} aria-hidden />}
        {recording ? 'Stop dictation' : label}
      </button>
      {notice && <small className="dictate-notice" role="status">{notice}</small>}
    </>;
  }

  return { mic, recording, toggle };
}

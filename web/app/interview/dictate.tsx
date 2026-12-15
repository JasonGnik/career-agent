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

export function useDictation(value: string, onChange: (value: string) => void, onSend?: (answer: string) => void) {
  const speech = useRef<Speech | null>(null);
  const [recording, setRecording] = useState(false);
  const [notice, setNotice] = useState('');

  useEffect(() => () => {
    const current = speech.current;
    speech.current = null;
    current?.abort();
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
    const finish = (message = '') => {
      speech.current = null;
      setRecording(false);
      setNotice(message);
    };
    const fallback = 'Couldn’t hear you. Try again or type your answer.';
    try {
      const session = new Recognition();
      speech.current = session;
      session.lang = navigator.language;
      session.continuous = true;
      session.interimResults = true;
      session.onresult = ({ results }) => {
        if (speech.current !== session) return;
        const transcript = Array.from(results, result => result[0].transcript.trim()).join(' ');
        const answer = [value, transcript].filter(Boolean).join(' ');
        const command = onSend && results[results.length - 1]?.isFinal && answer.match(/\b(stop dictation|send answer)[.!?]?$/i);
        if (command) {
          const text = answer.slice(0, command.index).trim();
          finish();
          session.abort();
          if (text && command[1].toLowerCase() === 'send answer') onSend(text);
          else onChange(text);
        } else onChange(answer);
      };
      session.onend = () => { if (speech.current === session) finish(); };
      session.onerror = () => { if (speech.current === session) finish(fallback); };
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

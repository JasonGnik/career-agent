import { api } from '../api';
import type { Intake } from './intake-fields';

type Events = {
  status: (status: string) => void;
  caption: (speaker: 'user' | 'agent', text: string) => void;
  draft: (data: Intake) => void;
  error: (message: string) => void;
};
type Session = { token: string; setup?: object };
type Call = Events & {
  signal: AbortSignal;
  track: MediaStreamTrack;
  ready: () => void;
  onPaste: (notify: (text: string) => void) => void;
  record: (args: { asked?: string[] }, transcript?: string) => Promise<string>;
  usage: (data: unknown, eventId?: string, transcription?: boolean) => void;
};

const lost = 'The call disconnected. Check your draft and resume the call.';
const unsaved = 'I couldn’t save your last answer. Please check your draft before continuing.';

export async function startCall(provider: 'gemini' | 'openai', events: Events, signal: AbortSignal) {
  signal.throwIfAborted();
  if (!navigator.mediaDevices?.getUserMedia) throw new Error('Microphone access requires HTTPS or localhost.');

  const controller = new AbortController();
  const lifetime = controller.signal;
  let timer: ReturnType<typeof setTimeout>;
  let pending = Promise.resolve();
  let running = false;
  let failed = false;
  const cancel = () => controller.abort();
  signal.addEventListener('abort', cancel);
  lifetime.addEventListener('abort', () => {
    signal.removeEventListener('abort', cancel);
    clearTimeout(timer);
  });

  try {
    const audio = provider === 'gemini' ? new AudioContext({ sampleRate: 16000 }) : null;
    lifetime.addEventListener('abort', () => void audio?.close());
    if (audio) await audio.resume();
    lifetime.throwIfAborted();
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
    const release = () => stream.getTracks().forEach(track => track.stop());
    if (lifetime.aborted) release();
    lifetime.throwIfAborted();
    lifetime.addEventListener('abort', release);
    const track = stream.getAudioTracks()[0];
    const error = (message: string) => {
      if (lifetime.aborted) return;
      controller.abort(new Error(message));
      if (running) events.error(message);
    };
    track.onended = () => error('Microphone disconnected. Reconnect it and resume your call.');
    events.status('Connecting…');
    timer = setTimeout(() => error('The call timed out. Check your connection and try again.'), 85000);
    const session = await api<Session>('/profile/voice/session', {
      method: 'POST', body: JSON.stringify({ provider }), signal: lifetime,
    });
    lifetime.throwIfAborted();

    const record = (args: { asked?: string[]; answers?: unknown[] }, transcript?: string) => {
      const checkList = transcript && args.asked?.some(field =>
        field === 'families.wanted' || field === 'locations.tiers');
      const body = JSON.stringify(checkList ? { ...args, transcript } : args);
      events.status('Saving…');
      // Finish accepted turns in order even if the caller hangs up during a save.
      const save = pending.then(async () => {
        const result = await api<{ draft: Intake; guidance: string }>('/profile/voice/turn', {
          method: 'POST', body, signal: AbortSignal.timeout(15000),
        });
        if (!signal.aborted) events.draft(result.draft);
        return result.guidance;
      });
      pending = save.then(() => {}, () => { failed = true; error(unsaved); });
      return save;
    };

    const call_id = crypto.randomUUID();
    const received = new Set<string>();
    let sequence = 0;
    let receipts = Promise.resolve();
    const usage: Call['usage'] = (data, eventId, transcription = false) => {
      if (eventId && received.has(eventId)) return;
      if (eventId) received.add(eventId);
      const body = JSON.stringify({ call_id, provider, sequence: sequence++, usage: data, transcription });
      const save = () => api<void>('/profile/voice/usage', {
        method: 'POST', body, keepalive: true, signal: AbortSignal.timeout(3000),
      });
      receipts = receipts.then(save).catch(save).catch(() => {
        try { sessionStorage.setItem('incomplete-call-cost', call_id); } catch {}
      });
    };
    let notifyPaste: (text: string) => void;
    const onPaste: Call['onPaste'] = notify => { notifyPaste = notify; };
    await new Promise<void>((resolve, reject) => {
      lifetime.addEventListener('abort', () => reject(lifetime.reason));
      const ready = () => { usage(null); resolve(); };
      const call = { ...events, error, signal: lifetime, ready, track, record, usage, onPaste };
      const connection = audio ? gemini(call, session, audio) : openai(call, session);
      connection.catch(() => error('Couldn’t connect to the voice provider. Try starting another call.'));
    });
    clearTimeout(timer);
    lifetime.throwIfAborted();
    running = true;
    events.status('Listening');
    return {
      async paste(field: string, value: string) {
        const guidance = await record({ answers: [{ field, value }] });
        if (lifetime.aborted) return;
        events.status('Listening');
        const { invalid, next, ask_ids } = JSON.parse(guidance);
        if (invalid.includes(field)) throw new Error('Check the link and try again.');
        notifyPaste('A link was saved in the call form. Continue with the next question. ' +
          JSON.stringify({ next, ask_ids }));
      },
      mute(muted: boolean) { track.enabled = !muted; },
      async stop() {
        cancel();
        await Promise.all([pending, receipts]);
        if (failed) throw new Error(unsaved);
      },
    };
  } catch (reason) {
    const cause = lifetime.reason ?? reason;
    cancel();
    if (cause instanceof DOMException && cause.name === 'NotAllowedError') {
      throw new Error('Allow microphone access in your browser and try again.');
    }
    throw cause;
  }
}

async function openai(call: Call, { token }: Session) {
  const peer = new RTCPeerConnection();
  const speaker = new Audio();
  call.signal.addEventListener('abort', () => {
    peer.close();
    speaker.pause();
    speaker.srcObject = null;
  });
  peer.ontrack = ({ streams, track }) => {
    speaker.srcObject = streams[0] ?? new MediaStream([track]);
    speaker.play().catch(() => call.error('Allow audio playback to hear your interviewer.'));
  };
  peer.onconnectionstatechange = () => {
    if (peer.connectionState === 'failed') call.error(lost);
  };
  peer.addTrack(call.track);
  const channel = peer.createDataChannel('oai-events');
  const send = (value: object) => channel.send(JSON.stringify(value));
  call.onPaste(text => {
    send({ type: 'conversation.item.create', item: {
      type: 'message', role: 'user', content: [{ type: 'input_text', text }],
    } });
    send({ type: 'response.create' });
  });
  channel.onopen = () => {
    call.ready();
    send({ type: 'response.create' });
  };
  channel.onclose = channel.onerror = () => call.error(lost);

  // Only the response that still owns the floor may ask a follow-up.
  let turn = 0;
  let spoken = '';
  channel.onmessage = async event => {
    if (call.signal.aborted) return;
    try {
      const { type, transcript, response, usage, item_id } = JSON.parse(event.data);
      switch (type) {
        case 'input_audio_buffer.speech_started':
          spoken = '';
          turn++;
          call.status('Listening');
          break;
        case 'output_audio_buffer.started': call.status('Speaking'); break;
        case 'output_audio_buffer.stopped': call.status('Listening'); break;
        case 'conversation.item.input_audio_transcription.completed':
          if (usage) call.usage(usage, item_id, true);
          spoken = transcript || '';
          if (transcript) call.caption('user', transcript);
          break;
        case 'response.output_audio_transcript.done':
          if (transcript) call.caption('agent', transcript);
          break;
        case 'response.created': turn++; break;
        case 'response.done': {
          if (response.usage) call.usage(response.usage, response.id);
          if (response.status === 'failed') return call.error(lost);
          if (response.status !== 'completed') return;
          const current = turn;
          const results = [];
          for (const item of response.output) {
            if (item.type !== 'function_call' || item.name !== 'record_turn') continue;
            results.push({ id: item.call_id, saved: call.record(JSON.parse(item.arguments), spoken) });
          }
          for (const { id, saved } of results) {
            const output = await saved;
            if (call.signal.aborted) return;
            send({ type: 'conversation.item.create', item: {
              type: 'function_call_output', call_id: id, output,
            } });
          }
          if (results.length && current === turn) send({ type: 'response.create' });
          break;
        }
        case 'error': call.error(lost);
      }
    } catch { call.error(lost); }
  };

  const offer = await peer.createOffer();
  await peer.setLocalDescription(offer);
  const answer = await fetch('https://api.openai.com/v1/realtime/calls', {
    method: 'POST', body: offer.sdp, signal: call.signal,
    headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/sdp' },
  });
  if (!answer.ok) throw new Error();
  await peer.setRemoteDescription({ type: 'answer', sdp: await answer.text() });
}

function playback(audio: AudioContext, events: Events) {
  const queue = new Set<AudioBufferSourceNode>();
  let end = 0;
  return {
    interrupt() {
      queue.forEach(source => source.stop());
      queue.clear();
      end = 0;
    },
    play(data: string) {
      const pcm = new Int16Array(Uint8Array.from(atob(data), char => char.charCodeAt(0)).buffer);
      const buffer = audio.createBuffer(1, pcm.length, 24000);
      const samples = buffer.getChannelData(0);
      for (let i = 0; i < pcm.length; i++) samples[i] = pcm[i] / 32768;
      const source = audio.createBufferSource();
      source.buffer = buffer;
      source.connect(audio.destination);
      if (!queue.size) events.status('Speaking');
      queue.add(source);
      source.onended = () => {
        if (queue.delete(source) && !queue.size) events.status('Listening');
      };
      const start = Math.max(end, audio.currentTime);
      source.start(start);
      end = start + buffer.duration;
    },
  };
}

async function gemini(call: Call, { token, setup }: Session, audio: AudioContext) {
  await audio.audioWorklet.addModule('/call-microphone.js');
  call.signal.throwIfAborted();
  const mic = audio.createMediaStreamSource(new MediaStream([call.track]));
  const capture = new AudioWorkletNode(audio, 'call-microphone', { numberOfOutputs: 0 });
  mic.connect(capture);
  const speaker = playback(audio, call);
  const url = 'wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.' +
    'GenerativeService.BidiGenerateContentConstrained?access_token=' + encodeURIComponent(token);

  let socket: WebSocket;
  let resumeTimer: ReturnType<typeof setTimeout>;
  call.signal.addEventListener('abort', () => {
    clearTimeout(resumeTimer);
    speaker.interrupt();
    capture.port.close();
    mic.disconnect();
    socket?.close();
  });

  function connect(handle?: string) {
    socket = new WebSocket(url);
    socket.binaryType = 'arraybuffer';
    const send = (value: object) => socket.send(JSON.stringify(value));
    call.onPaste(text => send({ realtimeInput: { text } }));
    let resume = '';
    let user = '';
    let retryTranscript = '';
    let agent = '';
    let active = false;
    let streaming = false;
    const awaiting = new Set<string>();
    const flush = () => {
      if (user.trim()) call.caption('user', user.trim());
      if (agent.trim()) call.caption('agent', agent.trim());
      user = agent = '';
    };

    socket.onopen = () => send({ setup: handle ? { ...setup, sessionResumption: { handle } } : setup });
    socket.onclose = () => {
      if (call.signal.aborted) return;
      if (!resume) return call.error(lost);
      call.status('Reconnecting…');
      resumeTimer = setTimeout(() => call.error(lost), 12000);
      connect(resume);
    };
    capture.port.onmessage = ({ data }) => {
      if (!active || socket.readyState !== WebSocket.OPEN) return;
      if (!call.track.enabled) {
        if (streaming) send({ realtimeInput: { audioStreamEnd: true } });
        streaming = false;
        return;
      }
      if (socket.bufferedAmount > 150000) return call.error(lost);
      streaming = true;
      const bytes = btoa(String.fromCharCode(...new Uint8Array(data)));
      send({ realtimeInput: { audio: { mimeType: 'audio/pcm;rate=16000', data: bytes } } });
    };
    socket.onmessage = async ({ data }) => {
      if (call.signal.aborted) return;
      try {
        const message = JSON.parse(typeof data === 'string' ? data : new TextDecoder().decode(data));
        if (message.usageMetadata) call.usage(message.usageMetadata);
        if (message.error) return call.error(lost);
        if (message.setupComplete) {
          active = true;
          clearTimeout(resumeTimer);
          if (handle) call.status('Listening');
          else {
            call.ready();
            send({ realtimeInput: { text: 'Begin the interview.' } });
          }
        }
        const update = message.sessionResumptionUpdate;
        if (update) resume = update.resumable ? update.newHandle : '';
        const content = message.serverContent;
        if (content) {
          if (content.interrupted) {
            retryTranscript = '';
            speaker.interrupt();
            flush();
            call.status('Listening');
          }
          user += content.inputTranscription?.text ?? '';
          agent += content.outputTranscription?.text ?? '';
          for (const part of content.modelTurn?.parts ?? []) {
            if (part.inlineData?.mimeType.startsWith('audio/pcm')) speaker.play(part.inlineData.data);
          }
          if (content.turnComplete) {
            if (user.trim() && !agent && !content.interrupted && !message.toolCall &&
                message.usageMetadata && !message.usageMetadata.responseTokenCount) {
              retryTranscript = user.trim();
              send({ realtimeInput: {
                text: 'The candidate finished speaking. Use record_turn for this answer and ask your next question. ' +
                  'Candidate transcript: ' + JSON.stringify(user.trim()),
              } });
            }
            if (!message.toolCall) flush();
          }
        }
        for (const id of message.toolCallCancellation?.ids ?? []) awaiting.delete(id);
        if (message.toolCall) {
          const transcript = user.trim() || retryTranscript;
          retryTranscript = '';
          flush();
          resume = '';
          const results = [];
          for (const { name, id, args } of message.toolCall.functionCalls) {
            if (name !== 'record_turn') throw new Error();
            awaiting.add(id);
            const saved = call.record(args, transcript);
            results.push(saved.then(guidance => ({ name, id, response: { guidance } })));
          }
          const functionResponses = (await Promise.all(results)).filter(reply => awaiting.delete(reply.id));
          if (!call.signal.aborted && functionResponses.length) {
            send({ toolResponse: { functionResponses } });
          }
        }
      } catch { call.error(lost); }
    };
  }
  connect();
}

import assert from 'node:assert/strict';
import test, { type TestContext } from 'node:test';
import { startCall } from '../../app/interview/live';

function replace(t: TestContext, name: string, value: unknown) {
  const original = Object.getOwnPropertyDescriptor(globalThis, name);
  Object.defineProperty(globalThis, name, { configurable: true, value });
  t.after(() => {
    if (original) Object.defineProperty(globalThis, name, original);
    else Reflect.deleteProperty(globalThis, name);
  });
}

function browser(t: TestContext, provider: 'gemini' | 'openai') {
  const track = { enabled: true, stopped: false, stop() { this.stopped = true; } };
  const devices = { getUserMedia: async () => ({ getTracks: () => [track], getAudioTracks: () => [track] }) };
  replace(t, 'navigator', { mediaDevices: devices });
  const answers: unknown[] = [];
  const replies: unknown[] = [];
  const captions: string[] = [];
  const errors: string[] = [];
  const drafts: unknown[] = [];
  const reports: { call_id: string; sequence: number; usage: unknown; transcription: boolean }[] = [];
  const events = {
    status() {},
    error(message: string) { errors.push(message); },
    caption(speaker: string, text: string) { captions.push(speaker + ' ' + text); },
    draft(value: unknown) { drafts.push(value); },
  };
  replace(t, 'fetch', async (url: string, init: RequestInit) => {
    if (url === '/api/profile/voice/session') {
      assert.deepEqual(JSON.parse(String(init.body)), { provider });
      return Response.json({ token: 'temporary', setup: { model: 'models/gemini-4-live' } });
    }
    if (url === 'https://api.openai.com/v1/realtime/calls') {
      assert.equal(new Headers(init.headers).get('Authorization'), 'Bearer temporary');
      return new Response('answer');
    }
    if (url === '/api/profile/voice/usage') {
      reports.push(JSON.parse(String(init.body)));
      return Response.json(null);
    }
    assert.equal(url, '/api/profile/voice/turn');
    const args = JSON.parse(String(init.body));
    answers.push(args);
    return Response.json({ draft: args, guidance: 'ask about pay' });
  });
  const controller = new AbortController();
  return { start: () => startCall(provider, events, controller.signal), controller,
    track, devices, answers, replies, captions, errors, drafts, reports };
}

const args = { answers: [{ field: 'years.experience', value: '2' }] };

test('WebRTC returns tool results once, waits for in-flight notes before review and releases the mic', async t => {
  const b = browser(t, 'openai');
  const channel = {
    onopen() {},
    onmessage: async (_: unknown) => {},
    send(data: string) { b.replies.push(JSON.parse(data)); },
  };
  let closed = false;
  replace(t, 'Audio', class { pause() {} });
  replace(t, 'RTCPeerConnection', class {
    createDataChannel() { return channel; }
    addTrack() {}
    createOffer() { return { sdp: 'offer' }; }
    setLocalDescription() {}
    setRemoteDescription() { channel.onopen(); }
    close() { closed = true; }
  });
  const call = await b.start();
  call.mute(true);
  assert.equal(b.track.enabled, false);
  call.mute(false);
  assert.equal(b.track.enabled, true);
  const receive = (message: object) => channel.onmessage({ data: JSON.stringify(message) });
  const tool = { type: 'function_call', name: 'record_turn', call_id: 'abc', arguments: JSON.stringify(args) };
  const done = { type: 'response.done', response: { status: 'completed', output: [tool] } };
  await receive({ type: 'response.function_call_arguments.done', ...args });
  await receive(done);
  assert.deepEqual(b.answers, [args]);
  assert.deepEqual(b.replies, [
    { type: 'response.create' },
    { type: 'conversation.item.create', item: { type: 'function_call_output', call_id: 'abc', output: 'ask about pay' } },
    { type: 'response.create' },
  ]);
  const cancelled = { type: 'response.done', response: { id: 'r', status: 'cancelled', usage: { input_tokens: 8 } } };
  await receive(cancelled);
  await receive(cancelled);
  await receive({ type: 'conversation.item.input_audio_transcription.completed', item_id: 's', usage: { input_tokens: 5 } });
  const saving = receive(done);
  await call.stop();
  assert.deepEqual(b.drafts, [args, args]);
  await saving;
  assert.equal(b.replies.length, 3);
  assert.ok(b.track.stopped && closed);
  assert.deepEqual(b.reports.map(r => [r.sequence, r.usage, r.transcription]), [
    [0, null, false], [1, { input_tokens: 8 }, false], [2, { input_tokens: 5 }, true],
  ]);
  assert.deepEqual(b.errors, []);
});

test('Gemini streams audio, interrupts playback, saves notes and resumes using the last valid handle', async t => {
  const b = browser(t, 'gemini');
  let socket: Socket;
  let stopped = 0;
  const port = { close() {}, onmessage: (_: unknown) => {} };
  class Socket {
    static OPEN = 1;
    readyState = 1;
    constructor(url: string) {
      assert.match(url, /BidiGenerateContentConstrained\?access_token=temporary$/);
      socket = this;
      queueMicrotask(() => {
        this.onopen();
        void this.receive({ setupComplete: {} });
      });
    }
    onopen() {}
    onclose() {}
    onmessage = async (_: unknown) => {};
    send(data: string) { b.replies.push(JSON.parse(data)); }
    receive(msg: object) { return this.onmessage({ data: new TextEncoder().encode(JSON.stringify(msg)).buffer }); }
    close() { this.onclose(); }
  }
  replace(t, 'WebSocket', Socket);
  replace(t, 'MediaStream', class {});
  replace(t, 'AudioWorkletNode', class { port = port; });
  replace(t, 'AudioContext', class {
    audioWorklet = { addModule() {} };
    resume() {}
    close() {}
    createMediaStreamSource() { return { connect() {}, disconnect() {} }; }
    createBuffer() { return { getChannelData: () => new Float32Array(1) }; }
    createBufferSource() { return { connect() {}, start() {}, stop() { stopped++; } }; }
  });
  const call = await b.start();
  port.onmessage({ data: new Uint8Array([0, 0]).buffer });
  assert.deepEqual(b.replies[2], { realtimeInput: { audio: { mimeType: 'audio/pcm;rate=16000', data: 'AAA=' } } });
  await socket!.receive({ serverContent: {
    outputTranscription: { text: 'How long?' },
    modelTurn: { parts: [{ inlineData: { mimeType: 'audio/pcm;rate=24000', data: 'AAA=' } }] },
  } });
  await socket!.receive({ serverContent: { interrupted: true, inputTranscription: { text: 'Two years' } } });
  assert.equal(stopped, 1);
  await socket!.receive({ toolCall: { functionCalls: [{ id: 'x', name: 'record_turn', args }] } });
  assert.deepEqual(b.answers, [args]);
  assert.deepEqual(b.replies.at(-1), { toolResponse: {
    functionResponses: [{ id: 'x', name: 'record_turn', response: { guidance: 'ask about pay' } }],
  } });
  assert.deepEqual(b.captions, ['agent How long?', 'user Two years']);
  const silent = { serverContent: { turnComplete: true }, usageMetadata: { promptTokenCount: 42 } };
  await socket!.receive(silent);
  assert.equal(b.replies.length, 4);
  await socket!.receive({ serverContent: { inputTranscription: { text: 'I live in Chicago.' } } });
  await socket!.receive(silent);
  assert.deepEqual(b.replies.at(-1), { realtimeInput: {
    text: 'The candidate finished speaking. Use record_turn for this answer and ask your next question. ' +
      'Candidate transcript: "I live in Chicago."',
  } });
  await socket!.receive(silent);
  assert.equal(b.replies.length, 5);
  await socket!.receive({ sessionResumptionUpdate: { resumable: true, newHandle: 'next' } });
  socket!.close();
  await Promise.resolve();
  assert.deepEqual(b.replies.at(-1), { setup: { model: 'models/gemini-4-live', sessionResumption: { handle: 'next' } } });
  await socket!.receive({ usageMetadata: { promptTokenCount: 64 } });
  await call.stop();
  assert.equal(new Set(b.reports.map(r => r.call_id)).size, 1);
  assert.deepEqual(b.reports.map(r => r.usage), [null, ...Array(3).fill(silent.usageMetadata), { promptTokenCount: 64 }]);
  assert.ok(b.track.stopped);
  assert.deepEqual(b.errors, []);
});

test('cancel while awaiting microphone permission releases the late stream', async t => {
  const b = browser(t, 'openai');
  const started = b.start();
  b.controller.abort();
  await assert.rejects(started, { name: 'AbortError' });
  assert.ok(b.track.stopped);
});

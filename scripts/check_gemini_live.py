"""Paid Gemini 4 Live checks with synthetic speech. Requires GEMINI_API_KEY, piper and ffmpeg.

Set PIPER_MODEL to a local voice (e.g. en_US-lessac-medium.onnx with its .json).

uv run --project backend --with websockets python scripts/check_gemini_live.py
Append private transcripts/*.txt paths for multi-turn calls with matching keys/*.json.
Each line is one synthetic reply. Only use synthetic inputs approved for Google.
"""
import argparse
import asyncio
from base64 import b64decode, b64encode
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import quote

from websockets.asyncio.client import connect

from adversarial_eval import normalized
from career_agent.interview_intake import Turn, interview
from career_agent.interview_text import _digits
from career_agent.store import Store
from career_agent.voice_call import TOOL, VoiceTurn, guidance, instructions
from career_agent.voice_provider import create_session


def speech(text):
    wav = subprocess.check_output(['piper', '-m', os.environ['PIPER_MODEL'], '-f', '-'],
                                  input=text.encode(), timeout=30)
    pcm = subprocess.check_output(['ffmpeg', '-loglevel', 'error', '-i', '-', '-ar', '16000', '-ac', '1',
                                   '-f', 's16le', '-'], input=wav, timeout=15)
    return bytes(16000) + pcm + bytes(48000)


def price(usage):
    # https://aistudio.google.com/docs/pricing#gemini-4-live
    def audio_tokens(kind):
        return sum(item['tokenCount'] for item in usage.get(kind + 'TokensDetails', [])
                   if item['modality'] == 'AUDIO')

    incoming = audio_tokens('prompt')
    outgoing = audio_tokens('response')
    text_in = usage['promptTokenCount'] - incoming
    text_out = usage.get('responseTokenCount', 0) - outgoing + usage.get('thoughtsTokenCount', 0)
    return (text_in * .75 + incoming * 3 + text_out * 4.50 + outgoing * 12) / 1e6


async def stream(socket, pcm):
    start = monotonic()
    for offset in range(0, len(pcm), 1280):
        frame = pcm[offset:offset + 1280]
        await socket.send(json.dumps({'realtimeInput': {'audio': {
            'mimeType': 'audio/pcm;rate=16000', 'data': b64encode(frame).decode(),
        }}}))
        await asyncio.sleep(start + (offset + len(frame)) / 32000 - monotonic())
    await socket.send(json.dumps({'realtimeInput': {'audioStreamEnd': True}}))


async def reply(socket, store):
    end = 0
    caption = ''
    calls = 0
    cost = 0
    async for frame in socket:
        message = json.loads(frame)
        if 'usageMetadata' in message:
            cost += price(message['usageMetadata'])
        if 'toolCall' in message:
            responses = []
            for call in message['toolCall']['functionCalls']:
                if call['name'] != TOOL['name']:
                    raise ValueError('Unexpected tool')
                turn = VoiceTurn.model_validate(call['args'])
                draft = interview(store, 'synthetic', voice=turn)
                responses.append({'id': call['id'], 'name': call['name'], 'response': {'guidance': guidance(draft)}})
                calls += 1
            await socket.send(json.dumps({'toolResponse': {'functionResponses': responses}}))
        content = message.get('serverContent', {})
        for part in content.get('modelTurn', {}).get('parts', []):
            audio = part.get('inlineData', {})
            if audio.get('mimeType', '').startswith('audio/pcm') and audio.get('data'):
                end = max(end, monotonic()) + len(b64decode(audio['data'])) / 48000
        caption += content.get('inputTranscription', {}).get('text', '')
        if not content.get('turnComplete'):
            continue
        usage = message.get('usageMetadata')
        if caption.strip() and not calls and not end and usage and not usage.get('responseTokenCount'):
            await socket.send(json.dumps({'realtimeInput': {
                'text': 'The candidate finished speaking. Use record_turn for this answer and ask your next question. '
                        'Candidate transcript: ' + json.dumps(caption.strip()),
            }}))
            caption = ''
        if end:
            await asyncio.sleep(end - monotonic())
            return calls, cost
    raise ValueError('No spoken reply')


async def run(store, lines):
    clips = [speech(line) for line in lines]
    prompt = instructions(interview(store, 'synthetic'))
    start = monotonic()
    cost = 0
    stage = 'minting credential'
    try:
        session = await create_session('gemini', os.environ['GEMINI_API_KEY'], prompt, TOOL)
        url = ('wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.'
               'GenerativeService.BidiGenerateContentConstrained?access_token=' + quote(session['token'], safe=''))
        stage = 'opening socket'
        async with connect(url) as socket:
            stage = 'waiting for setupComplete'
            await socket.send(json.dumps({'setup': session['setup']}))
            if 'setupComplete' not in json.loads(await asyncio.wait_for(socket.recv(), 15)):
                raise ValueError('Setup failed')
            for index, pcm in enumerate([None, *clips]):
                if pcm is None:
                    await socket.send(json.dumps({'realtimeInput': {'text': 'Begin the interview.'}}))
                else:
                    stage = f'sending reply {index}'
                    await stream(socket, pcm)
                stage = f'waiting for spoken response {index}'
                calls, charge = await asyncio.wait_for(reply(socket, store), 30)
                cost += charge
                print(f'turn {index}, {calls} tool calls, {(monotonic() - start)/60:.2f} min, '
                      f'cumulative estimated USD {cost:.5f}', flush=True)
                if not charge:
                    raise SystemExit('No token usage reported.')
                if cost >= .5:
                    raise SystemExit('Reached the per-call spend limit.')
    except Exception as exc:
        raise SystemExit(f'Gemini Live failed while {stage} ({type(exc).__name__}).') from None


def comparable(key, value):
    value = normalized(key, value)
    if key == 'notice_period':
        return _digits(value)
    if key == 'experience_summary':
        return value.rstrip('.')
    return value


def check(store, path):
    if path:
        lines = [line for line in path.read_text().splitlines() if line.strip()]
        key = path.parent.parent / 'keys' / (path.stem + '.json')
        expected = json.loads(key.read_text())['expected']
        if len(lines) < 2 or not expected:
            raise SystemExit('Supply multiple replies and a complete answer key.')
    else:
        lines = ["I have two years, but I'd apply to jobs asking four to five."]
        expected = {'years.experience': 2, 'years.stretch': 3}

    asyncio.run(run(store, lines))
    draft = interview(store, 'synthetic')
    values = draft['values']
    failed = [k for k, v in expected.items() if k not in values or comparable(k, values[k]) != comparable(k, v)]
    print(f'{len(expected) - len(failed)}/{len(expected)} matched. Mismatches', failed)
    extras = set(draft['edited']) - expected.keys()
    for alias, source in [('display_name', 'legal_name'), ('summary', 'experience_summary'), ('location', 'city')]:
        if alias in extras and source in expected and comparable(source, values[alias]) == comparable(source, expected[source]):
            extras.remove(alias)
    if path and extras:
        print('Unexpected edits', sorted(extras))
        return False
    if failed or draft['issues'] or (path and draft['missing']):
        print('Unresolved fields', list(draft['issues']), draft['missing'] if path else [])
        return False
    if path:
        interview(store, 'synthetic', Turn(confirm=True))
        saved = interview(store, 'synthetic')
        return saved['confirmed'] and all(saved['values'].get(k) == values[k] for k in expected)
    print('PASS Gemini Live recognized two years plus three stretch years and replied with audio.')
    return True


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('transcripts', nargs='*', type=Path)
    args = parser.parse_args()
    if not os.getenv('GEMINI_API_KEY'):
        raise SystemExit('Set GEMINI_API_KEY in your shell to run this paid check.')
    if not os.getenv('PIPER_MODEL'):
        raise SystemExit('Set PIPER_MODEL to a local Piper .onnx voice.')
    passed = True
    for number, path in enumerate(args.transcripts or [None], 1):
        print('Call', number, flush=True)
        with TemporaryDirectory() as root:
            passed &= check(Store(Path(root)), path)
    if not passed:
        raise SystemExit('Gemini Live profile check failed.')

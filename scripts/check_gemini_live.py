"""Paid synthetic smoke. Run with GEMINI_API_KEY and espeak-ng installed.

uv run --project backend --with websockets python scripts/check_gemini_live.py
"""
import asyncio
from base64 import b64encode
import io
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote
import wave

from websockets.asyncio.client import connect

from career_agent.interview_intake import FIELDS, interview
from career_agent.store import Store
from career_agent.voice_call import TOOL, VoiceTurn, instructions
from career_agent.voice_provider import create_session


def synthetic_reply():
    sound = subprocess.check_output([
        'espeak-ng', '-v', 'en-us', '-s', '145', '--stdout',
        "I have two years, but I'd apply to jobs asking four to five.",
    ])
    with wave.open(io.BytesIO(sound)) as wav:
        return wav.getframerate(), wav.readframes(wav.getnframes())


async def check(store):
    rate, audio = synthetic_reply()
    expected = {'years.experience': 2, 'years.stretch': 3}
    prompt = instructions(dict(fields=FIELDS, values={}, missing=list(expected),
                               issues={}, optional=[], changed=[], manual=[]))
    session = await create_session('gemini', os.environ['GEMINI_API_KEY'], prompt, TOOL)
    url = ('wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.'
           'GenerativeService.BidiGenerateContentConstrained?access_token=' + quote(session['token'], safe=''))
    async with connect(url) as socket:
        await socket.send(json.dumps({'setup': session['setup']}))
        if 'setupComplete' not in json.loads(await socket.recv()):
            raise ValueError('Setup failed')
        frame_bytes = (rate // 25) * 2
        for start in range(0, len(audio), frame_bytes):
            await socket.send(json.dumps({'realtimeInput': {'audio': {
                'mimeType': f'audio/pcm;rate={rate}',
                'data': b64encode(audio[start:start + frame_bytes]).decode(),
            }}}))
            await asyncio.sleep(.04)
        await socket.send(json.dumps({'realtimeInput': {'audioStreamEnd': True}}))
        captured = {}
        async for frame in socket:
            message = json.loads(frame)
            if 'toolCall' in message:
                replies = []
                for call in message['toolCall']['functionCalls']:
                    turn = VoiceTurn.model_validate(call['args'])
                    captured = interview(store, 'synthetic', voice=turn)['values']
                    replies.append({'id': call['id'], 'name': call['name'],
                                    'response': {'guidance': 'Saved. Invite review in one sentence.'}})
                await socket.send(json.dumps({'toolResponse': {'functionResponses': replies}}))
            parts = message.get('serverContent', {}).get('modelTurn', {}).get('parts', [])
            if captured and any(p.get('inlineData', {}).get('data') for p in parts):
                if any(captured.get(k) != v for k, v in expected.items()):
                    raise ValueError('Mismatched years')
                print('PASS Gemini Live recognized two years plus three stretch years and replied with audio.')
                return
        raise ValueError('No audio response')


if __name__ == '__main__':
    if not os.getenv('GEMINI_API_KEY'):
        raise SystemExit('Set GEMINI_API_KEY in your shell to run this paid check.')
    try:
        with TemporaryDirectory() as root:
            asyncio.run(asyncio.wait_for(check(Store(Path(root))), 45))
    except Exception as exc:
        raise SystemExit(f'Gemini Live smoke failed ({type(exc).__name__}). Check model access, audio and tool output.') from None

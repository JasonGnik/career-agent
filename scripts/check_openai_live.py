"""Paid, synthetic audio probes. Requires espeak-ng, ffmpeg and OPENAI_API_KEY.

uv run --project backend --with websockets python scripts/check_openai_live.py
"""
import asyncio
import base64
import json
import os
import random
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from websockets.asyncio.client import connect

from career_agent.interview_intake import Turn, interview
from career_agent.store import Store
from career_agent.voice_call import TOOL, VoiceTurn, guidance, instructions
from career_agent.voice_provider import MODELS, openai_session

CASES = {
    'range': ("I have two years, but I'd apply to jobs asking four to five.",
              {'years.experience': 2, 'years.stretch': 3}),
    'correction': ("My minimum is eighty thousand. Wait, make that ninety thousand. "
                   "On applications I'd ask for a hundred and ten thousand.",
                   {'pay.minimum_annual_usd': 90000, 'salary_expectation': 110000}),
    'ramble': ("Well, so, I used to move a lot, which was fine back then, I guess. "
               "Now I wouldn't relocate. I can give two weeks notice. "
               "For the job search let's look at twelve jobs a week.",
               {'willing_to_relocate': False, 'notice_period': 'two weeks', 'picks': 12, 'period': 'week'}),
    'jargon': ("I want full time software testing jobs. My friend suggested C S M. "
               "What does that even mean?", {'families.wanted': ['qa_test_engineer'], 'employment_types': ['full_time']}),
}


def old_followup(draft):
    # 13e14a1 grouped the first three missing contact details in one question.
    fields = [draft['fields'][k] for k in draft['missing'][:3]]
    assert len(fields) == 3 and all(f['group'] == 'About you' for f in fields)
    a, b, c = [f['label'].lower() for f in fields]
    return f'Could you share your {a}, {b}, and {c}?'


def audio(text):
    wave = subprocess.check_output(['espeak-ng', '-v', 'en-us', '-s', '147', '--stdout', text])
    raw = subprocess.check_output(['ffmpeg', '-loglevel', 'error', '-i', '-', '-ar', '24000', '-ac', '1',
                                   '-f', 's16le', '-'], input=wave)
    return base64.b64encode(raw).decode()


def price(usage):
    source, target = usage['input_token_details'], usage['output_token_details']
    cached = source.get('cached_tokens_details', {})
    return (source['text_tokens'] * .60 + source['audio_tokens'] * 10
            - cached.get('text_tokens', 0) * .54 - cached.get('audio_tokens', 0) * 9.70
            + target['text_tokens'] * 2.40 + target['audio_tokens'] * 20) / 1e6


async def probe(store, line, key):
    config = openai_session(instructions(interview(store, 'live')), TOOL)
    config.pop('model')
    config['audio']['input'] = {'turn_detection': None}
    config['max_output_tokens'] = 900
    url = 'wss://api.openai.com/v1/realtime?model=' + MODELS['openai']
    cost = 0
    async with connect(url, additional_headers={'Authorization': 'Bearer ' + key}) as socket:
        async def send(kind, **kwargs):
            await socket.send(json.dumps({'type': kind, **kwargs}))

        async def receive(kind):
            while True:
                event = json.loads(await socket.recv())
                if event['type'] == 'error':
                    raise SystemExit('Realtime declined the probe: ' + str(event['error'].get('code')))
                if event['type'] == kind:
                    return event

        await receive('session.created')
        await send('session.update', session=config)
        await receive('session.updated')
        await send('conversation.item.create', item=dict(type='message', role='assistant',
                   content=[dict(type='text', text='Tell me about yourself and the job you want. '
                                  'You can include your contact details in the same reply.')]))
        await send('input_audio_buffer.append', audio=audio(line))
        await send('input_audio_buffer.commit')
        await receive('input_audio_buffer.committed')
        for _ in range(3):
            await send('response.create')
            response = (await receive('response.done'))['response']
            if response['status'] != 'completed':
                raise SystemExit('Realtime did not complete the response.')
            cost += price(response['usage'])
            followup = ''
            for item in response['output']:
                if item['type'] == 'function_call':
                    turn = VoiceTurn.model_validate_json(item['arguments'])
                    draft = interview(store, 'live', voice=turn)
                    await send('conversation.item.create', item=dict(type='function_call_output',
                               call_id=item['call_id'], output=guidance(draft)))
                elif item['type'] == 'message':
                    followup += ' '.join(p.get('transcript', '') for p in item['content'])
            if followup:
                return interview(store, 'live'), followup, cost
    raise SystemExit('No spoken follow-up.')


def judge(line, old, new, key):
    pair = [old, new]
    random.SystemRandom().shuffle(pair)
    request = 'Which follow-up listens better, helps the candidate, and avoids repetition? Reply A, B, or tie.'
    response = httpx.post('https://api.openai.com/v1/chat/completions', timeout=30,
                          headers={'Authorization': 'Bearer ' + key},
                          json={'model': 'gpt-4.1-mini', 'max_completion_tokens': 10,
                                'messages': [dict(role='system', content=request),
                                             dict(role='user', content=json.dumps(dict(candidate=line, A=pair[0], B=pair[1])))]})
    response.raise_for_status()
    body = response.json()
    winner = body['choices'][0]['message']['content'].strip()
    usage = body['usage']
    cost = (usage['prompt_tokens'] * .4 + usage['completion_tokens'] * 1.6) / 1e6
    if winner not in ('A', 'B') or old == new:
        return 'tie', cost
    return ('live' if pair['AB'.index(winner)] == new else 'old'), cost


async def main():
    key = os.environ.get('OPENAI_API_KEY')
    if not key:
        raise SystemExit('Set OPENAI_API_KEY for this paid synthetic check.')
    total = 0
    passed = True
    for name, (line, expected) in CASES.items():
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            old = interview(store, 'old', Turn(text=line, focus='legal_name'))
            prompt = old_followup(old)
            current, followup, cost = await asyncio.wait_for(probe(store, line, key), 60)
            winner, judge_cost = judge(line, prompt, followup, key)
            total += cost + judge_cost
            def mismatches(draft):
                values = draft['values'].copy()
                if str(values.get('notice_period')).lower() in ('2 weeks', 'two weeks'):
                    values['notice_period'] = 'two weeks'
                return [k for k, v in expected.items() if values.get(k) != v]

            wrong, old_wrong = mismatches(current), mismatches(old)
            unexpected = sorted(set(current['edited']) - expected.keys())
            print(name, 'old mismatches', old_wrong, 'live mismatches', wrong, 'unexpected', unexpected,
                  'judge', winner,
                  'cumulative USD', round(total, 5))
            passed &= not wrong and not unexpected and winner == 'live'
    if not passed:
        raise SystemExit('Some focused probes missed the target.')


if __name__ == '__main__':
    asyncio.run(main())

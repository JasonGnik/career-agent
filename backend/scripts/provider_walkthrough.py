"""Exercise a production web build against FastAPI with offline provider and ATS fixtures."""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from urllib.request import urlopen

import httpx
import httpx2
import uvicorn
from playwright.sync_api import expect, sync_playwright

from career_agent.config import ROOT, environment_settings

SCOPE = 'local-candidate'
QUESTION = 'Describe a project with reporting tools in one sentence.'
ANSWER = 'I built a sample reporting tool.'
BASE = 'http://127.0.0.1:3012'


def reply(tool):
    if tool == 'draft_apply_answers':
        return {'responses': [{'field_id': QUESTION, 'answer': {'text': ANSWER, 'fact_ids': ['sample-tool']}}]}
    if tool == 'check_apply_card':
        return {'supported_indices': [0]}
    assert tool == 'check_atomic_claims'
    return {'claims': [dict(text=ANSWER, types=['plain'], basis='candidate',
             fact_ids=['sample-tool'], reason='The profile records this.', verdict='supported')]}


def anthropic_request(transport, request):
    assert request.url.host == 'api.anthropic.com'
    key = request.headers.get('x-api-key') or request.headers['authorization'].split()[-1]
    if key == 'invalid-fixture':
        return httpx.Response(401)
    assert key == 'valid-fixture'
    if request.method == 'GET':
        return httpx.Response(200, json={'id': 'claude-haiku-5-5'})
    if request.url.path.endswith('count_tokens'):
        return httpx2.Response(200, json={'input_tokens': 600})
    tool = json.loads(request.content)['tools'][0]['name']
    block = dict(type='tool_use', id='tool_1', name=tool, input=reply(tool))
    return httpx2.Response(200, json=dict(id='msg_1', type='message', role='assistant', model='claude-haiku-5-5',
                          content=[block], stop_reason='tool_use', usage=dict(input_tokens=600, output_tokens=15)))


def prepare(store):
    from career_agent.apply_deck import execute_deck
    from career_agent.ats_schema import FormField
    from career_agent.deck_offline import fixture_schema

    def form(posting):
        schema = fixture_schema(posting)
        schema.fields.append(FormField(id=QUESTION, name=QUESTION, label=QUESTION, type='textarea',
                                       raw_type='textarea', required=True))
        return schema

    run = store.claim()
    assert run and run['payload']['stage'] == 'prepare'
    card = execute_deck(store, run, reader=form)
    assert card['status'] == 'needs_you', card['status']
    return card['finder_id']


def find(page, store):
    from functools import partial
    from career_agent.finder.runtime import run_finder
    from career_agent.store import now
    from career_agent.worker import tick

    resume_id = store.get(SCOPE, 'settings', 'finder_resume')['document_id']
    with store.db() as db:
        db.execute("""INSERT INTO profile_facts VALUES ('sample-tool',?,'experience','experience.demo.bullet.tool',
            '"Built a sample reporting tool"','resume',?,'Built a sample reporting tool.',1,'active',?,?)""",
            (SCOPE, resume_id, now(), now()))
    page.goto(BASE + '/finder')
    page.get_by_role('button', name='Find new jobs').click()
    progress = page.get_by_text(re.compile(r'^(Search queued|Finding jobs)'))
    expect(progress).to_be_visible()
    with (patch('career_agent.finder.queue.run_live', partial(run_finder, dry_run=True)),
          patch('career_agent.deck_freshness.posting_live', return_value=True)):
        assert tick(store)[0]
    expect(progress).not_to_be_visible()
    expect(page.get_by_role('link', name='Review jobs')).to_have_attribute('href', '/apply')
    cards = len(store.all(SCOPE, 'apply_card'))
    assert cards >= 2, page.locator('main').inner_text()[:500]
    expect(page.get_by_text(re.compile(
        rf' · {cards} found across searches · {cards} picked for preparation$'
    ))).to_be_visible()


def simulated_call(socket):
    answers = {
        'legal_name': 'Taylor Placeholder', 'email': 'taylor@example.test', 'phone': '3125550123',
        'city': 'Chicago', 'experience_summary': 'QA Engineer', 'families.wanted': ['qa_test_engineer'],
        'levels.keep': ['associate', 'mid_senior_level'], 'employment_types': ['full_time'],
        'years.experience': 2, 'years.maximum': 5, 'degree.held': 'bachelor',
        'locations.tiers': [['chicago_il', 'remote_us']], 'work_modes': ['remote', 'hybrid', 'on_site'],
        'pay.minimum_annual_usd': 0, 'travel.cut_above': 't61_100', 'travel.rank_lower_above': 't11_25',
        'work_authorization.status': 'us_citizen', 'work_authorization.needs_sponsorship': False,
        'clearance.held': 'none', 'clearance.will_obtain': True, 'start_date': '2030-01-01',
        'notice_period': 'two weeks', 'willing_to_relocate': False, 'picks': 20, 'period': 'week',
    }
    sent = False

    def tool(number, edits, manual):
        rows = [dict(field=k, value=v if isinstance(v, str) else json.dumps(v)) for k, v in edits.items()]
        args = dict(answers=rows, manual=manual, asked=[])
        call = dict(id=str(number), name='record_turn', args=args)
        socket.send(json.dumps(dict(toolCall=dict(functionCalls=[call]))))

    def receive(frame):
        nonlocal sent
        data = json.loads(frame)
        if 'setup' in data:
            socket.send('{"setupComplete":{}}')
        if not sent and data.get('realtimeInput', {}).get('audio', {}).get('data'):
            sent = True
            tool(1, answers, [])
        if 'toolResponse' in data:
            result = data['toolResponse']['functionResponses'][0]
            if result['id'] == '1':
                status = json.loads(result['response']['guidance'])
                assert not status['invalid']
                tool(2, {}, status['remaining'])

    socket.on_message(receive)


def walkthrough(page, store, evidence):
    def click(name):
        page.get_by_role('button', name=name, exact=True).click()

    def shot(name):
        page.screenshot(path=evidence / f'{name}.png', full_page=True)
        print(name, flush=True)

    def draft(provider):
        number = prepare(store)
        page.goto(BASE + f'/apply?card={number}')
        article = page.get_by_role('article')
        expect(article).to_have_attribute('aria-busy', 'false', timeout=15000)
        assert 'answer_draft_run_id' not in store.get(SCOPE, 'apply_card', f'finder-{number}')
        click('Yes, draft answers')
        expect(page.get_by_role('button', name='Yes, draft answers')).to_have_count(0, timeout=15000)
        page.get_by_role('button', name='drafted').click()
        answer = page.get_by_role('region', name='Proposed application').get_by_label(QUESTION)
        expect(answer).to_have_value(ANSWER, timeout=10000)
        card = store.get(SCOPE, 'apply_card', f'finder-{number}')
        events = store.events(SCOPE, card['answer_draft_run_id'])
        calls = [e['payload'] for e in events if e['kind'] == 'usage']
        tools = [e['payload']['tool'] for e in events if e['kind'] == 'tool_started']
        print(provider, tools, flush=True)
        assert tools == ['draft_apply_answers', 'check_atomic_claims', 'check_apply_card']
        assert len(calls) == 3 and all(c.get('provider', 'anthropic') == provider for c in calls)
        shot(f'apply-{provider}')

    page.set_default_timeout(6000)
    page.route('**/api/profile/voice/session', lambda route: route.fulfill(
        json={'token': 'fixture', 'setup': {'model': 'models/gemini-4-live'}}))
    page.route_web_socket('wss://generativelanguage.googleapis.com/**', simulated_call)
    page.goto(BASE + '/interview')
    expect(page.get_by_label('Gemini API key')).to_be_visible()
    expect(page.get_by_role('button', name='Start call')).to_be_disabled()
    shot('01-no-key')
    page.get_by_label('Resume file').set_input_files(dict(
        name='resume.txt', mimeType='text/plain', buffer=b'Taylor Placeholder\ntaylor@example.test\nBuilt a sample reporting tool.\nSkills: SQL'))
    expect(page.get_by_text('resume.txt')).to_be_visible()
    page.get_by_role('link', name='Skip the call, answer manually').click()
    expect(page.get_by_role('button', name=re.compile('taylor@example.test'))).to_be_visible()
    assert store.get(SCOPE, 'settings', 'finder_profile') is None
    shot('01-manual')
    page.get_by_role('link', name='Back to call').click()
    page.get_by_label('Gemini API key').fill('synthetic')
    click('Save key')
    expect(page.get_by_role('button', name='Start call')).to_be_enabled()
    shot('01-key-only')
    assert 'CAREER_ALLOW_LIVE' not in json.loads((store.app_path.parent / 'provider.json').read_text())
    page.reload()
    expect(page.get_by_role('button', name='Start call')).to_be_enabled()
    shot('01-upgraded')
    click('Start call')
    expect(page.get_by_text('Ready to review', exact=False)).to_be_visible(timeout=15000)
    assert store.get(SCOPE, 'settings', 'finder_profile') is None
    shot('01-call')
    click('End & review')
    page.get_by_role('button', name=re.compile('^Extra years')).click()
    expect(page.get_by_label('Extra years', exact=True)).to_have_value('3')
    page.get_by_label('Extra years', exact=True).fill('4')
    click('Save answer')
    page.get_by_role('dialog').wait_for(state='hidden')
    page.reload()
    expect(page.get_by_role('button', name=re.compile('^Extra years 4'))).to_be_visible()
    shot('01-review')
    click('Confirm profile & open Apply')
    page.wait_for_url('**/apply')
    assert store.get(SCOPE, 'settings', 'finder_profile')['criteria']['years']['stretch'] == 4
    page.goto(BASE + '/settings')
    page.get_by_role('radio', name='Codex CLI').check()
    click('Test connection')
    expect(page.get_by_text('Codex CLI is signed in with ChatGPT.')).to_be_visible()
    shot('02-cli')
    click('Save settings')
    expect(page.get_by_text('Settings saved')).to_be_visible()
    find(page, store)
    shot('finder-results')
    draft('codex')
    page.goto(BASE + '/settings')
    page.get_by_role('radio', name='Anthropic').check()
    key = page.get_by_label('Anthropic API key')
    key.fill('invalid-fixture')
    click('Test connection')
    expect(page.locator('form').get_by_role('alert')).to_contain_text('401')
    shot('04-401')
    key.fill('valid-fixture')
    click('Test connection')
    expect(page.locator('form').get_by_role('status')).to_contain_text('accepted')
    click('Save settings')
    expect(page.get_by_text('Settings saved')).to_be_visible()
    page.reload()
    expect(key).to_have_value('')
    page.get_by_text('Anthropic rates per million tokens').click()
    for label, value in [('Per run', '1'), ('Total', '10'), ('Input', '0.1'), ('Output', '0.5')]:
        expect(page.get_by_label(f'{label} (USD)')).to_have_value(value)
    shot('05-settings')
    page.goto(BASE + '/finder')
    expect(page.get_by_role('button', name='Find new jobs')).to_be_enabled()
    shot('06-finder')
    draft('anthropic')
    page.goto(BASE + '/tracker')
    expect(page.get_by_role('heading', name='What’s moving.')).to_be_visible()
    assert not store.all(SCOPE, 'submission_attempt')
    assert not any(r.get('status') == 'submitted' for r in store.all(SCOPE, 'application'))
    shot('08-tracker')


def run():
    data = Path(os.environ['CAREER_DATA_DIR']).resolve()
    if any(data.iterdir()) or environment_settings() or 'CAREER_ALLOW_SUBMIT' in os.environ:
        sys.exit('Requires an empty data directory, no provider overrides and submission disabled.')
    routes = json.loads((ROOT / 'web/.next/routes-manifest.json').read_text())['rewrites']
    destinations = [r['destination'] for rules in routes.values() for r in rules]
    if destinations != ['http://127.0.0.1:8012/:path*']:
        sys.exit('Build web with CAREER_API_ORIGIN=http://127.0.0.1:8012')
    for port in (8012, 3012):
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(('127.0.0.1', port))
    evidence = Path(sys.argv[1]).resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    os.environ.update(CAREER_WEB_PORT='3012', CAREER_API_PORT='8012')
    from career_agent.api import app

    cli = data / 'codex'
    cli.write_text(f'#!{sys.executable}\n' + """
import json, sys
from pathlib import Path
if sys.argv[1:] == ['login', 'status']:
    print('Logged in using ChatGPT')
else:
    tool = json.loads(sys.stdin.read().split('\\n', 1)[1])['tools'][0]['name']
    replies = json.loads(Path(__file__).with_suffix('.json').read_text())
    Path(sys.argv[sys.argv.index('-o')+1]).write_text(json.dumps(dict(tool=tool, content=json.dumps(replies[tool]))))
""")
    cli.chmod(0o700)
    cli.with_suffix('.json').write_text(json.dumps({name: reply(name) for name in
        ('draft_apply_answers', 'check_apply_card', 'check_atomic_claims')}))
    os.environ['PATH'] = str(data) + os.pathsep + os.environ['PATH']
    if shutil.which('codex') != str(cli):
        sys.exit('The CLI fixture must be executable.')
    api = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=8012, log_level='warning'))
    thread = Thread(target=api.run, daemon=True)
    thread.start()
    web = subprocess.Popen(['node_modules/.bin/next', 'start', '-H', '127.0.0.1', '-p', '3012'], cwd=ROOT / 'web')
    try:
        for _ in range(80):
            assert web.poll() is None and thread.is_alive()
            try:
                with urlopen(BASE + '/api/health', timeout=1) as response:
                    if response.status == 200:
                        break
            except OSError:
                time.sleep(.1)
        else:
            raise RuntimeError('Build web with CAREER_API_ORIGIN=http://127.0.0.1:8012')
        with (patch.object(httpx.HTTPTransport, 'handle_request', anthropic_request),
              patch.object(httpx2.HTTPTransport, 'handle_request', anthropic_request),
              patch.object(socket.socket, 'connect', side_effect=AssertionError('Unexpected socket')),
              sync_playwright() as pw):
            browser = pw.chromium.launch(headless=True, args=['--use-fake-device-for-media-stream',
                                                               '--use-fake-ui-for-media-stream'])
            page = browser.new_page(viewport={'width': 1440, 'height': 960})
            try:
                walkthrough(page, app.state.store, evidence)
            except Exception:
                page.screenshot(path=evidence / 'failure.png', full_page=True)
                raise
            finally:
                browser.close()
    finally:
        web.terminate()
        web.wait(timeout=10)
        api.should_exit = True
        thread.join(timeout=10)


if __name__ == '__main__':
    run()

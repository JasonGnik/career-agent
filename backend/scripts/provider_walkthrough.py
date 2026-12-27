"""Exercise a production web build against FastAPI with offline provider and ATS fixtures."""
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from threading import Thread
from unittest.mock import patch

import httpx
import httpx2
import uvicorn
from playwright.sync_api import expect, sync_playwright

from career_agent.config import ROOT, environment_settings

SCOPE = 'local-candidate'
QUESTION = 'Describe a project with reporting tools in one sentence.'
ANSWER = 'I built a sample reporting tool.'
REQUIRED = 'What would you improve in our reporting process?'
SUGGESTION = 'I would start by checking reports for missing data.'
BASE = 'http://127.0.0.1:3012'


def reply(tool):
    if tool == 'mark_swaps':
        return dict(swaps=[dict(quote=quote, occurrence=1, token=token) for quote, token in
                           [('Canopy', 'company'), ('Designer', 'role'), ('Taylor Placeholder', 'name')]])
    if tool == 'propose_profile':
        return proposed_answers()
    if tool == 'draft_required_answers':
        return dict(answers=[dict(field_id='1', answer=SUGGESTION, ask='')])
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
        return httpx.Response(200, json={'data': [{'id': 'claude-haiku-5-5'}]})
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
        for label in (REQUIRED, QUESTION):
            schema.fields.append(FormField(id=label, name=label, label=label, type='textarea',
                                           raw_type='textarea', required=label == REQUIRED))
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
    page.get_by_role('button', name='Find jobs', exact=True).click()
    progress = page.get_by_role('heading', name='Finding jobs')
    expect(progress).to_be_visible()
    with (patch('career_agent.finder.queue.run_live', partial(run_finder, dry_run=True)),
          patch('career_agent.deck_freshness.posting_live', return_value=True)):
        assert tick(store)[0]
    expect(progress).not_to_be_visible()
    page.wait_for_url('**/apply')
    cards = len(store.all(SCOPE, 'apply_card'))
    assert cards >= 2, page.locator('main').inner_text()[:500]


def proposed_answers():
    return dict(values={
        'legal_name': 'Taylor Placeholder', 'email': 'taylor@example.com', 'phone': '3125550123',
        'experience_summary': 'I built a sample reporting tool.', 'years.experience': 2,
        'adjacent_roles': ['Test Engineer'],
    }, skipped=[])


def review_matches(page, store, shot, started):
    from functools import partial
    from career_agent.apply_deck import execute_deck
    from career_agent.deck_offline import fixture_with_letter
    from career_agent.finder.runtime import run_finder
    from career_agent.worker import tick

    expect(page.get_by_text('20 per day', exact=False)).to_be_visible()
    page.get_by_role('button', name='Find jobs', exact=True).click()
    expect(page.get_by_role('heading', name='Finding jobs')).to_be_visible()
    shot('04-search')
    with (patch('career_agent.finder.queue.run_live', partial(run_finder, dry_run=True)),
          patch('career_agent.deck_freshness.posting_live', return_value=True)):
        assert tick(store)[0]
    page.wait_for_url('**/apply')
    for _ in range(2):
        run = store.claim()
        assert run and run['payload']['stage'] == 'prepare'
        card = execute_deck(store, run, reader=fixture_with_letter)
        assert card['status'] == 'ready', card.get('reason')
        assert card['job']['company'] in card['letter'] and card['job']['title'] in card['letter']
    article = page.get_by_role('article')
    expect(article).to_be_visible(timeout=12000)
    elapsed = time.monotonic() - started
    print(f'Home to first prepared match: {elapsed:.1f}s', flush=True)
    assert elapsed < 180
    shot('05-application')
    article.get_by_role('button', name='No', exact=True).click()
    for label, action in [('No', 'reject'), ('Yes — Dry run', 'accept')]:
        with page.expect_response(re.compile(r'/decision$')) as response:
            article.get_by_role('button', name=label, exact=True).click()
        assert response.value.ok
        body = response.value.request.post_data_json
        assert body['action'] == action and not body['live']
        page.wait_for_timeout(500)
        shot('06-' + action)
    page.goto(BASE + '/interview#review')
    expect(page.get_by_role('button', name=re.compile('taylor@example.com'))).to_be_visible()
    shot('07-profile')
    states = {row['status'] for row in store.all(SCOPE, 'apply_card')}
    assert 'rejected_by_user' in states and 'filling' in states, states
    assert not store.all(SCOPE, 'submission_attempt')
    assert not any(row.get('status') == 'submitted' for row in store.all(SCOPE, 'application'))


def walkthrough(page, store, evidence, flow):
    def click(name):
        page.get_by_role('button', name=name, exact=True).click()

    def shot(name):
        page.wait_for_timeout(300)
        page.screenshot(path=evidence / f'{name}.png', full_page=True)
        if flow:
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), name
        print(name, flush=True)

    def draft(provider):
        from career_agent.worker import execute_application

        number = prepare(store)
        with store.db() as db:
            run, = db.execute("""SELECT * FROM runs WHERE scope=? AND status='queued'
                AND json_extract(payload,'$.agent')='draft_answers'
                AND json_extract(payload,'$.finder_id')=?""", (SCOPE, number))
        execute_application(store, {**dict(run), "payload": json.loads(run["payload"])}, keep_tabs=False)
        assert store.get(SCOPE, "apply_card", f"finder-{number}").get("answer_draft_run_id")
        page.goto(BASE + f'/apply?card={number}')
        article = page.get_by_role('article')
        expect(article).to_have_attribute('aria-busy', 'false', timeout=15000)
        expect(page.get_by_text('Preparing application answers…', exact=True)).to_have_count(0, timeout=15000)
        page.get_by_role('button', name=re.compile('^Application answers')).click()
        answer = page.get_by_role('region', name='Proposed application').get_by_label(QUESTION)
        expect(answer).to_have_value(ANSWER, timeout=10000)
        card = store.get(SCOPE, 'apply_card', f'finder-{number}')
        assert card['answers'][REQUIRED]['value'] == SUGGESTION
        assert card['answers'][REQUIRED]['needs_review']
        events = store.events(SCOPE, card['answer_draft_run_id'])
        calls = [e['payload'] for e in events if e['kind'] == 'usage']
        tools = [e['payload']['tool'] for e in events if e['kind'] == 'tool_started']
        print(provider, tools, flush=True)
        assert tools == ['draft_required_answers', 'draft_apply_answers', 'check_atomic_claims', 'check_apply_card']
        assert len(calls) == len(tools) and all(c.get('provider', 'anthropic') == provider for c in calls)
        shot(f'apply-{provider}')

    page.set_default_timeout(6000)
    source = b'Taylor Placeholder\ntaylor@example.com\n3125550123\n2 years of experience\nBuilt a sample reporting tool.\nSkills: SQL'
    if not flow:
        page.goto(BASE + '/interview')
        expect(page.get_by_role('heading', name='Start with your résumé')).to_be_visible()
        expect(page.get_by_role('link', name='View profile')).to_be_visible()
        shot('01-no-key')
        page.get_by_label('Resume file').set_input_files(dict(
            name='resume.txt', mimeType='text/plain', buffer=source))
        expect(page.get_by_text('resume.txt')).to_be_visible()
        page.get_by_role('link', name='View profile').click()
        expect(page.get_by_role('button', name=re.compile('taylor@example.com'))).to_be_visible()
        assert store.get(SCOPE, 'settings', 'finder_profile') is None
        shot('01-manual')
    page.goto(BASE + '/settings#advanced')
    page.get_by_role('radio', name='Anthropic').check()
    page.get_by_label('Paste your Anthropic API key').fill('valid-fixture')
    click('Connect Anthropic')
    expect(page.get_by_text('Anthropic connected.', exact=True)).to_be_visible()
    started = time.monotonic()
    if flow:
        page.goto(BASE)
        page.get_by_role('link', name='Start the interview').click()
        shot('01-resume')
    else:
        page.goto(BASE + '/interview')
    page.get_by_label('Resume file').set_input_files(dict(
        name='updated.txt', mimeType='text/plain', buffer=source))
    expect(page.get_by_text('updated.txt')).to_be_visible()

    advances_on_choice = {'Would you relocate', 'What’s your US work status', 'Will you need visa sponsorship',
                          'Which security clearance', 'Would you obtain', 'What’s your highest'}
    already_advanced = False

    def advance(heading, *choices):
        nonlocal already_advanced
        if not already_advanced:
            click('Next')
        expect(page.get_by_role('heading', name=heading)).to_be_visible()
        for choice in choices:
            click(choice)
        already_advanced = bool(choices and heading in advances_on_choice)

    advance('Which roles')
    expect(page.get_by_role('button', name='Test Engineer', exact=True)).to_be_visible()
    page.get_by_label('Job title').fill('QA Engineer')
    click('Add')
    advance('Which levels', 'Associate', 'Mid-Senior level')
    advance('Which types of work', 'Full-time')
    advance('Where would you work', 'Chicago, IL', 'Remote')
    advance('Would you relocate', 'No')
    advance('How much travel')
    page.get_by_role('slider', name='Maximum travel').press('End')
    advance('What’s your minimum')
    page.get_by_role('slider', name='Annual pay floor').press('Home')
    advance('What salary', 'Decide per job')
    advance('When can you start', 'In N weeks')
    advance('What’s your US work status', 'US citizen')
    advance('Will you need visa sponsorship', 'No')
    advance('Which security clearance', 'None')
    advance('Have you ever held a security clearance')
    advance('Would you obtain', 'Yes')
    advance('Do you have a noncompete', 'No')
    advance('How can employers reach you')
    expect(page.get_by_label('Email', exact=True)).to_have_value('taylor@example.com')
    page.get_by_label('Phone', exact=True).fill('3125550123')
    page.get_by_label('Phone country').fill('United States')
    page.get_by_label('Calling code').fill('+1')
    advance('What’s your home address')
    for label, value in [('Street address', '1 Example Road'), ('Home city', 'Chicago'), ('Home state', 'IL'),
                         ('Postal code', '60601'), ('Home country', 'United States'), ('Work countries', 'United States')]:
        page.get_by_label(label, exact=True).fill(value)
    advance('Which personal details')
    page.get_by_label('LinkedIn URL', exact=True).fill('https://linkedin.com/in/sample-candidate')
    page.get_by_label('Date of birth', exact=True).fill('1993-08-21')
    page.get_by_label('GPA', exact=True).fill('3.45')
    advance('Have you been convicted')
    advance('Which rules should Review use')
    advance('How many years of experience')
    expect(page.get_by_label('Years of experience')).to_have_value('2')
    advance('How many people', 'None')
    advance('What’s your highest', 'Bachelor’s')
    advance('Where did you study')
    page.get_by_label('School', exact=True).fill('Example University')
    advance('What’s your current role')
    page.get_by_label('Current company', exact=True).fill('Example Company')
    page.get_by_label('Current title', exact=True).fill('QA Engineer')
    advance('How recent')
    advance('How many jobs', 'Per day' if flow else 'Per week')
    pace = page.get_by_role('slider', name='Jobs to review')
    pace.press('Shift+ArrowRight')
    pace.press('Shift+ArrowRight')
    if flow:
        shot('02-pace')
    advance('How should we handle cover letters', 'Yes, use it')
    if flow:
        click('Import my letter')
        page.get_by_label('Your letter').fill('Dear Canopy, I’m applying for Designer.\n\nTaylor Placeholder')
        click('Find swaps')
        expect(page.get_by_role('dialog').get_by_text('{company}', exact=True)).to_be_visible()
        shot('02-letter')
        click('Confirm template')
        expect(page.get_by_role('dialog')).to_be_hidden()
    for topic in ('pronouns', 'gender', 'race', 'ethnicity', 'Hispanic or Latino', 'protected veteran',
                  'military spouse', 'transgender', 'sexual orientation', 'education level', 'disability'):
        advance(topic)
    click('Review profile')
    expect(page.get_by_role('heading', name='Review your profile')).to_be_visible()
    assert store.get(SCOPE, 'settings', 'finder_profile') is None
    page.get_by_role('button', name=re.compile('^Extra years')).click()
    expect(page.get_by_label('Extra years', exact=True)).to_have_value('2')
    page.get_by_label('Extra years', exact=True).fill('4')
    click('Save answer')
    page.get_by_role('dialog').wait_for(state='hidden')
    page.reload()
    expect(page.get_by_role('button', name=re.compile('^Extra years 4'))).to_be_visible()
    expect(page.get_by_role('button', name='School Example University')).to_be_visible()
    expect(page.get_by_role('button', name='Date of birth 1993-08-21')).to_be_visible()
    expect(page.get_by_role('button', name='LinkedIn URL https://linkedin.com/in/sample-candidate')).to_be_visible()
    shot('01-review')
    click('Confirm profile & see plan')
    page.wait_for_url('**/finder?view=applications')
    expect(page.get_by_role('button', name='Find jobs', exact=True)).to_be_enabled()
    shot('03-plan')
    if flow:
        return review_matches(page, store, shot, started)
    assert store.get(SCOPE, 'settings', 'finder_profile')['criteria']['years']['stretch'] == 4
    page.goto(BASE + '/settings#advanced')
    page.get_by_role('radio', name='Codex CLI').check()
    click('Test connection')
    expect(page.get_by_text('Codex CLI is signed in with ChatGPT.')).to_be_visible()
    shot('02-cli')
    click('Connect Codex CLI')
    expect(page.get_by_text('Codex CLI connected.', exact=True)).to_be_visible()
    find(page, store)
    shot('finder-results')
    draft('codex')
    page.goto(BASE + '/settings#advanced')
    page.get_by_role('radio', name='Anthropic').check()
    click('Replace Anthropic key')
    key = page.get_by_label('Paste your Anthropic API key')
    key.fill('invalid-fixture')
    click('Connect Anthropic')
    expect(page.locator('form').get_by_role('alert')).to_contain_text('Invalid or expired Anthropic key')
    shot('04-401')
    key.fill('valid-fixture')
    click('Connect Anthropic')
    expect(page.get_by_text('Anthropic connected.', exact=True)).to_be_visible()
    page.reload()
    expect(page.get_by_role('button', name='Replace Anthropic key')).to_be_visible()
    expect(key).to_have_count(0)
    page.get_by_text('Models and spending limits').click()
    page.get_by_text('Anthropic rates per million tokens').click()
    for label, value in [('Per run', '1'), ('Total', '10'), ('Input', '0.1'), ('Output', '0.5')]:
        expect(page.get_by_label(f'{label} (USD)')).to_have_value(value)
    shot('05-settings')
    page.goto(BASE + '/finder')
    expect(page.get_by_role('button', name='Find new jobs')).to_be_enabled()
    shot('06-finder')
    draft('anthropic')
    page.goto(BASE + '/tracker')
    expect(page.get_by_role('heading', name='Tracker', exact=True, level=1)).to_be_visible()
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
    key = secrets.token_hex(32)
    os.environ['CAREER_LOCAL_KEY'] = key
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
        ('draft_required_answers', 'draft_apply_answers', 'check_apply_card', 'check_atomic_claims')}))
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
                response = httpx.get(BASE + '/api/health', headers={'x-career-desktop': key}, timeout=1, trust_env=False)
                if response.status_code == 200:
                    break
            except httpx.TransportError:
                time.sleep(.1)
        else:
            raise RuntimeError('Build web with CAREER_API_ORIGIN=http://127.0.0.1:8012')
        with (patch.object(httpx.HTTPTransport, 'handle_request', anthropic_request),
              patch.object(httpx2.HTTPTransport, 'handle_request', anthropic_request),
              patch.object(socket.socket, 'connect', side_effect=AssertionError('Unexpected socket')),
              sync_playwright() as pw):
            flow = sys.argv[2] if len(sys.argv) > 2 else None
            viewport = {'width': 390, 'height': 844} if flow == 'mobile' else {'width': 1440, 'height': 960}
            browser = pw.chromium.launch(headless=True)
            context = browser.new_context(viewport=viewport, service_workers='block',
                                          has_touch=flow == 'mobile', is_mobile=flow == 'mobile',
                                          record_video_dir=evidence if flow else None, record_video_size=viewport)
            context.tracing.start(screenshots=True, snapshots=True)
            context.route(BASE + '/api/**', lambda route: route.fulfill(response=route.fetch(
                headers={**route.request.headers, 'x-career-desktop': key}, max_redirects=0)))
            page = context.new_page()
            try:
                walkthrough(page, app.state.store, evidence, flow)
            except Exception:
                page.screenshot(path=evidence / 'failure.png', full_page=True)
                raise
            finally:
                context.tracing.stop(path=evidence / 'trace.zip')
                context.close()
                if flow:
                    page.video.path().rename(evidence / 'flow.webm')
                browser.close()
    finally:
        web.terminate()
        web.wait(timeout=10)
        api.should_exit = True
        thread.join(timeout=10)


if __name__ == '__main__':
    run()

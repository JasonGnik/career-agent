"""Local replicas use public field identities. All HTTP requests end at a fixture route."""
from contextlib import nullcontext
import hashlib
from types import SimpleNamespace
from unittest.mock import MagicMock

from playwright.sync_api import sync_playwright
import pytest

from career_agent import applying
from career_agent.application_approvals import current_draft, approve_application
from career_agent.applications import save_application_profile
from career_agent.ats_drafting import Draft
from career_agent.ats_filler import fill_fields, prepare_route, readback
from career_agent.ats_schema import FormField, coverage
from test_applications import setup, SCOPE
from test_ats_forms import CASES, PROFILE, ROOT, load_form

RADIO = 'cards[c19667d4-9d0f-4f5a-8872-c66c6910973c][field0]'
PROSE = RADIO.replace('field0','field1')
AUTH = 'bed95633-1b6e-4cd0-9eaf-c5a9f75ac35d'
DATE = '3f4e05d4-dd62-48ef-96ca-d9f293ae18d4'
CASES_BY_BOARD = {
    'airbnb': {'first_name':'Robin', 'last_name':'River', 'email':PROFILE['email'], 'resume':['tailored.pdf'],
               'cover_letter':['letter.pdf'], 'question_70581080':'I enjoy working with hotels.',
               'question_70612837':['761620134']},
    'spotify': {'name':'Robin River', 'email':PROFILE['email'], 'resume':['tailored.pdf'],
                RADIO:['No'], PROSE:'I documented an onboarding workflow.'},
    'openai': {'_systemfield_name':'Robin River', '_systemfield_email':PROFILE['email'],
               '_systemfield_resume':['tailored.pdf'], DATE:'2027-01-04', AUTH:['yes']},
}
SAVED = {'question_70581080':'I enjoy working with hotels.', 'question_70612837':'Less than 6 years',
         RADIO:'No', PROSE:'I documented an onboarding workflow.'}


def replica(board):
    expected = CASES_BY_BOARD[board]
    _, posting, form = load_form(next(f for f in CASES if f.name.startswith(board)))
    fields = [f for f in form.fields if f.id in expected]
    assert len(fields) == len(expected)
    return posting, form.model_copy(update={'fields':fields}), expected


def serve(context, form):
    requests = []
    def handler(route):
        request = route.request
        requests.append((request.method, request.url))
        if request.url == form.apply_url and request.method == 'GET':
            html = (ROOT / 'replicas' / (form.ats + '.html')).read_text()
            route.fulfill(content_type='text/html', body=html + """<script>
              window.submitClicks=0; window.submitEvents=0;
              document.querySelector('form').addEventListener('submit',e=>{window.submitEvents++;e.preventDefault()});
              document.querySelector('form button:last-of-type:is([type=submit],#btn-submit)').onclick=()=>window.submitClicks++;
            </script>""")
        else:
            route.abort()
    context.route('**/*', handler)
    return requests


def test_approved_deck_fill_allows_only_required_hispanic_answer_without_decline():
    _, form, _ = replica('airbnb')
    yes_no = [dict(label='Yes', value='yes'), dict(label='No', value='no')]
    fields = [
        FormField(id='required', name='required', label='Are you Hispanic/Latino?', required=True,
                  survey=True, type='single_select', raw_type='select', options=yes_no),
        FormField(id='optional', name='optional', label='Are you Hispanic/Latino?', required=False,
                  survey=True, type='single_select', raw_type='select', options=yes_no),
        FormField(id='declinable', name='declinable', label='Are you Hispanic/Latino?', required=True,
                  survey=True, type='single_select', raw_type='select',
                  options=[*yes_no, dict(label='Decline to state', value='decline')]),
    ]
    form = form.model_copy(update={'fields': fields})
    draft = Draft(answers={f.id: dict(value='yes', source='profile.eeo.hispanic_or_latino') for f in fields},
                  **coverage(fields, {f.id for f in fields}))
    html = ''.join(f'<select name="{f.name}"><option value="">Choose</option>'
                   + ''.join(f'<option value="{o.value}">{o.label}</option>' for o in f.options) + '</select>'
                   for f in fields)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.route('**/*', lambda route: route.fulfill(content_type='text/html', body=html))
        page.goto(form.apply_url)
        assert fill_fields(page, form, draft, {})['filled_fields'] == ['declinable']
        report = fill_fields(page, form, draft, {}, allow_private_eeo=True)
        assert report['filled_fields'] == ['declinable', 'required']
        assert [row['raw_value'] for row in readback(page, form)] == [['yes'], [''], ['decline']]
        browser.close()


def test_approved_deck_fill_honors_only_the_employer_offered_pronouns_decline():
    _, form, _ = replica('airbnb')
    instruction = 'If you prefer not to answer, please enter "n/a".'
    field = FormField(id='decline', name='decline', label='Pronouns', description=instruction,
                      required=True, survey=True, type='text', raw_type='text')
    fields = [
        field,
        field.model_copy(update={'id': 'unoffered', 'name': 'unoffered', 'description': ''}),
        field.model_copy(update={'id': 'private', 'name': 'private'}),
    ]
    form = form.model_copy(update={'fields': fields})
    draft = Draft(answers={f.id: dict(value='they/them' if f.id == 'private' else 'n/a',
                                      source='survey decline') for f in fields},
                  **coverage(fields, {f.id for f in fields}))
    html = ''.join(f'<input name="{f.name}" required>' for f in fields)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.route('**/*', lambda route: route.fulfill(content_type='text/html', body=html))
        page.goto(form.apply_url)
        report = fill_fields(page, form, draft, {})
        assert report['filled_fields'] == ['decline']
        assert [row['raw_value'] for row in readback(page, form)] == ['n/a', '', '']
        browser.close()


@pytest.mark.parametrize('url,body', [
    ('https://boards-api.greenhouse.io/v1/boards/demo/jobs/8172510',None),
    ('https://api.lever.co/v0/postings/demo/posting?key=forbidden',None),
    ('https://jobs.lever.co/demo/posting/apply',None),
    ('https://jobs.ashbyhq.com/api/non-user-graphql?op=Submit',{'query':'mutation Submit { applicationFormSubmit }'}),
])
def test_prepare_guard_aborts_submit_requests(url, body):
    route = MagicMock()
    route.request = SimpleNamespace(url=url, method='POST', post_data_json=body, is_navigation_request=lambda:False)
    prepare_route(route, 'https://jobs.lever.co/demo/job/apply')
    route.abort.assert_called_once()
    route.fallback.assert_not_called()


def test_workflow_binds_tailored_file_and_live_values_to_approval(tmp_path, monkeypatch):
    monkeypatch.setattr('career_agent.deck_browser.submit_enabled', lambda: True)
    posting, form, _ = replica('airbnb')
    store = setup(tmp_path)
    save_application_profile(store, SCOPE, {**PROFILE,'answers':SAVED})
    store.put(SCOPE,'job','selected',dict(url=posting.apply_url,title=form.title,company='Airbnb'))
    materials = tmp_path / 'materials'
    materials.mkdir()
    items = {}
    for role, name in [('resume','tailored.pdf'),('cover_letter','letter.pdf')]:
        path = materials / name
        path.write_bytes(b'%PDF-offline ' + role.encode())
        items[role] = dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    writer = {'agent':'writing','job':{'id':'selected'},'writing_report':{'no_resume_changes':False,
              'resume_text':'The tailored draft.', 'artifacts':{'source_resume':'document:resume1',
              'job_id':'selected','documents':items}}}
    from career_agent.store import now
    import json
    with store.db() as db:
        db.execute('INSERT INTO runs VALUES (?,?,?,?,?)',('writer',SCOPE,'completed',json.dumps(writer),now()))
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context()
        serve(context, form)
        client = SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=lambda *a,**kw:browser))
        monkeypatch.setattr('playwright.sync_api.sync_playwright',lambda: nullcontext(client))
        monkeypatch.setattr(applying,'_connection',lambda root:dict(mode='headless',endpoint='offline',pid=42))
        monkeypatch.setattr(applying,'read_form',lambda selected:form if selected == posting else pytest.fail('Wrong job'))
        result = applying.execute_application(store,SCOPE,'selected',writing_run_id='writer',
                                               provider_factory=lambda *a,**kw:SimpleNamespace(run_cap=1))
        assert result['report']['status'] == 'ready_for_review', result['report']
        app_id = store.get_run(SCOPE,result['run_id'])['snapshot']['application_id']
        draft = current_draft(store,SCOPE,'selected',app_id)
        assert draft['resume_text'] == 'The tailored draft.' and draft['resume_name'] == 'tailored.pdf'
        version = draft['draft_version']
        with pytest.raises(ValueError,match='human approval'):
            applying.submit_approved_application(store,SCOPE,'selected',app_id,version)
        approve_application(store,SCOPE,'selected',app_id,version,'test human')
        page = context.pages[0]
        page.locator('#email').fill('changed@example.test')
        with pytest.raises(ValueError,match='readback'):
            applying.submit_approved_application(store,SCOPE,'selected',app_id,version)
        assert not store.get(SCOPE,'submission_attempt',app_id)
        (materials/'tailored.pdf').write_bytes(b'%PDF-different')
        assert current_draft(store,SCOPE,'selected',app_id) is None
        assert page.evaluate('!window.__careerSubmitOnce && !submitClicks && !submitEvents')
        browser.close()


def test_partial_preparation_preserves_unknown_required_and_never_enters_approval_queue(tmp_path, monkeypatch):
    """Exercise the worker and store even on hosts that cannot launch Chromium."""
    from career_agent import ats_preparation
    from career_agent.application_approvals import review_queue
    from career_agent.ats_schema import coverage
    posting, form, _ = replica('spotify')
    store = setup(tmp_path)
    store.put(SCOPE, 'job', 'selected', dict(url=posting.apply_url.removesuffix('/apply'),
              title=form.title, company='Spotify'))
    save_application_profile(store, SCOPE, PROFILE)
    page = MagicMock()
    page.goto.side_effect = lambda url, **kw: setattr(page, 'url', url)
    context = MagicMock()
    context.pages = []
    context.new_page.return_value = page
    browser = SimpleNamespace(contexts=[context])
    client = SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=lambda *a,**kw:browser))
    monkeypatch.setattr('playwright.sync_api.sync_playwright',lambda: nullcontext(client))
    monkeypatch.setattr(applying, '_connection', lambda root:dict(mode='headless',endpoint='offline',pid=42))
    monkeypatch.setattr(applying, 'read_form', lambda selected: form if selected == posting else pytest.fail('Wrong posting'))
    monkeypatch.setattr('career_agent.config.readiness', lambda **kw: {'ready':False})
    monkeypatch.setattr(ats_preparation, 'inspect_application', lambda page,script:dict(text='Spotify',controls=[]))
    def filled(page, schema, draft, files, *, file_hashes):
        assert page.url == schema.apply_url and set(files) == {'resume'}
        assert draft.answers[RADIO].value is None and draft.answers[PROSE].needs_review
        verified = {k:a.value for k,a in draft.answers.items() if a.value is not None}
        return dict(submitted=False, filled_fields=list(verified), verified_values=verified,
                    missing_required=[[RADIO],[PROSE]], failures={}, selector_handoffs=[], **coverage(schema.fields,set(verified)))
    monkeypatch.setattr(ats_preparation, 'fill_fields', filled)
    result = applying.execute_application(store,SCOPE,'selected')
    report = result['report']
    assert report['status'] == 'blocked' and report['field_coverage'] == 3/5
    assert not report['submitted'] and not report['submission_attempted']
    assert report['blocker_code'] == 'missing_candidate_fact' and len(report['answer_assessments']) == 2
    assert not review_queue(store,SCOPE)
    assert not store.all(SCOPE,'application_approval') and not store.all(SCOPE,'submission_attempt')
    events = {e['kind']:e['payload'] for e in store.events(SCOPE,result['run_id'])}
    assert events['ats_form_read']['source_url'] == posting.source_url
    assert events['ats_answers_drafted']['answers'][RADIO]['value'] is None


@pytest.mark.parametrize('board', CASES_BY_BOARD)
def test_review_requires_matching_field_values_and_attachment_contents(board, monkeypatch):
    from career_agent import ats_preparation
    from career_agent.application_tools import missing_required
    _, form, expected = replica(board)
    keys = CASES_BY_BOARD[board]
    file_hashes = {f.id:hashlib.sha256(f.id.encode()).hexdigest() for f in form.fields if f.file_upload}
    contact = [f.id for f in form.fields if f.name in ('name','first_name','last_name','email','_systemfield_name','_systemfield_email')]
    packet = dict(form=form.model_dump(), verified_values=expected, file_hashes=file_hashes,
        resume_sha256=next(iter(file_hashes.values())), contact_ids=contact, review_reasons={}, boolean_answers={})
    fields = [dict(index=i,id=f.id,name=f.name,label=f.label,type=f.type,raw_value=keys[f.id],
              value=str(keys[f.id]),sha256=file_hashes.get(f.id)) for i,f in enumerate(form.fields)]
    monkeypatch.setattr(ats_preparation,'readback',lambda page,schema:[dict(item) for item in fields])
    page = MagicMock(url=form.apply_url)
    page.evaluate.return_value = False
    page.inner_text.return_value = board + ' application'
    page.evaluate.side_effect = lambda expr: board if 'innerText' in expr else False
    observation = dict(url=page.url,title=board,text=board,controls=[dict(index=0,tag='button',type='submit',
                       label='Submit application',required=False,disabled=False)], validation_errors=[],pending_uploads=0)
    observation['missing_required'] = missing_required(observation)
    job = {'id':'job','url':form.apply_url,'company':board}
    steps = [{'action':'upload_resume'}, {'action':'contact_step_observed'}]
    _, _, target = ats_preparation.inspect_ats_review(page,packet,job,PROFILE,steps,observation)
    assert target['index'] == 0
    resume = next(f for f in fields if f['id'] in file_hashes)
    resume['sha256'] = 'file replaced under same filename'
    with pytest.raises(ValueError,match='Attached file'):
        ats_preparation.inspect_ats_review(page,packet,job,PROFILE,steps,observation)


def test_ashby_upload_and_autosave_allowed_only_for_live_fill():
    apply = 'https://jobs.ashbyhq.com/acme/123/application'
    graphql = 'https://jobs.ashbyhq.com/api/non-user-graphql'
    bucket = 'https://ashbyhq-infra-prd-main-app-uploaded-files-us-east-1.s3.us-east-1.amazonaws.com/'
    handle = {'operationName': 'ApiCreateFileUploadHandle', 'query': 'mutation ApiCreateFileUploadHandle($a: X) { fileUploadHandle }'}
    save = {'operationName': 'ApiSetFormValue', 'query': 'mutation ApiSetFormValue($a: X) { setFormValue }'}
    submit = {'operationName': 'ApiSubmitSingleApplicationFormAction', 'query': 'mutation ApiSubmitSingleApplicationFormAction { submit }'}
    smuggled = {'operationName': 'ApiSetFormValue', 'query': 'mutation ApiSetFormValue { a } mutation Submit { b }'}
    multipart = {'content-type': 'multipart/form-data; boundary=x'}
    cases = [(graphql, handle, {}, True), (graphql, save, {}, True), (bucket, None, multipart, True),
             (graphql, submit, {}, False), (graphql, smuggled, {}, False),
             (bucket + 'other', None, multipart, False), (bucket, None, {'content-type': 'application/json'}, False)]
    for live in (True, False):
        for url, body, headers, allowed in cases:
            route = MagicMock()
            route.request = SimpleNamespace(url=url, method='POST', post_data_json=body, headers=headers,
                                            is_navigation_request=lambda: False)
            prepare_route(route, apply, ashby_live=live)
            permitted = route.continue_.called
            assert permitted == (allowed and live), (url, body, live)
            assert route.abort.called != permitted


def test_location_option_matching_accepts_state_names_and_abbreviations():
    from career_agent.ats_filler import location_matches
    assert location_matches('Chicago, Illinois, United States', 'Chicago, IL, United States')
    assert not location_matches('Chicago Heights, Illinois, United States', 'Chicago, IL, United States')
    assert not location_matches('Chicago metropolitan area, United States', 'Chicago, IL, United States')
    assert not location_matches('Chicago, Ohio, United States', 'Chicago, IL, United States')


def test_recaptcha_widget_posts_pass_only_in_live_runs():
    for live in (True, False):
        for url, allowed in [('https://www.google.com/recaptcha/api2/reload?k=x', True),
                             ('https://www.google.com/recaptcha/enterprise/reload?k=x', True),
                             ('https://www.google.com/forms/submit', False),
                             ('https://evil.example/recaptcha/api2/reload', False),
                             ('https://0123456789abcdef0123456789abcdef.seondnsresolve.com/', True),
                             ('https://seondnsresolve.com.evil.example/', False)]:
            route = MagicMock()
            route.request = SimpleNamespace(url=url, method='POST', post_data_json=None, headers={},
                                            is_navigation_request=lambda: False)
            prepare_route(route, 'https://jobs.ashbyhq.com/acme/1/application', live_captcha=live)
            assert route.continue_.called == (allowed and live)


def test_greenhouse_formats_phone_after_widgets_mount():
    from career_agent.ats_drafting import draft_form

    _, form, _ = replica('airbnb')
    phone = FormField(id='phone', name='phone', label='Phone', type='phone', raw_type='input_text', required=True)
    form = form.model_copy(update={'fields': [phone]})
    draft = draft_form(form, {'phone': '+12025550142'}, {})
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.route('**/*', lambda route: route.fulfill(content_type='text/html', body="""
            <form id="application-form" class="application--form"><input type="tel" id="phone"></form>
            <script>
              const field = document.getElementById('phone');
              setTimeout(() => {
                field.value = '';
                field.oninput = () => { if (field.value === '+12025550142') field.value = '+1 202-555-0142'; };
                field.dataset.intlTelInputId = '0';
              }, 300);
            </script>"""))
        page.goto(form.apply_url)
        result = fill_fields(page, form, draft, {})
        assert result['verified_values'] == {'phone': '+1 202-555-0142'}
        browser.close()


def test_date_picker_uses_local_calendar_day_and_native_input_keeps_iso():
    from career_agent.ats_filler import _set

    field = FormField(id='start', name='start', label='Start date', type='date', raw_type='Date', required=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(locale='en-US', timezone_id='America/New_York')
        page.set_content("""<input type="text" placeholder="Pick date..."
            oninput="this.value=new Date(this.value).toLocaleDateString('en-US',{day:'2-digit',month:'2-digit',year:'numeric'})">
            <input type="date">""")
        assert _set(page, page.locator('[type=text]'), 'text', field, '2028-02-29') == '02/29/2028'
        assert _set(page, page.locator('[type=date]'), 'date', field, '2028-02-29') == '2028-02-29'
        browser.close()

"""Offline preparation, human approval and one-shot dispatch through their normal entry points."""
from contextlib import nullcontext
from importlib.util import find_spec
import inspect
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import pytest

from career_agent import applying
from career_agent.api import create_app, LOCAL_SCOPE
from career_agent.application_approvals import current_draft, review_queue
from career_agent.application_tools import VALIDATION
from test_applications import setup


def control(index, label, tag='button', kind='button', required=False):
    return dict(index=index, label=label, tag=tag, type=kind, required=required,
                disabled=False, filled=required, checked=False)


class EmployerForm:
    """Page and element boundary for a two-step Ashby application."""
    def __init__(self, job_id):
        self.url = 'https://jobs.ashbyhq.com/example/' + job_id
        self.page = MagicMock(url=self.url)
        self.page.evaluate.side_effect = self.evaluate
        self.page.inner_text.side_effect = lambda selector: self.body
        self.open = False
        self.filename = ''
        self.name = 'Test Candidate'
        self.submits = 0

    @property
    def body(self):
        return 'Example received your application. Thank you for applying.' if self.submits else 'Example ' + self.filename

    def evaluate(self, script, *args):
        if script == applying.OBSERVE:
            controls = ([control(0, 'Name', 'input', 'text', True), control(1, 'Email', 'input', 'email', True),
                         control(2, 'Resume', 'input', 'file'), control(3, 'Submit application', kind='submit')]
                        if self.open else [control(0, 'Apply now')])
            return dict(url=self.url, text=self.body, title='Analyst at Example', controls=controls)
        if script == VALIDATION:
            return dict(errors=[], pending_uploads=0, body_text=self.body)
        if 'document.body.innerText' in script:
            return self.body
        return False

    def element(self, index):
        element = MagicMock()
        if not self.open:
            element.click.side_effect = lambda **kwargs: setattr(self, 'open', True)
        elif index in (0, 1):
            element.input_value.return_value = [self.name, 'test@example.com'][index]
        elif index == 2:
            element.set_input_files.side_effect = lambda path, **kwargs: setattr(self, 'filename', Path(path).name)
            element.evaluate.return_value = self.body
            element.evaluate_handle.return_value.as_element.return_value = None
        elif index == 3:
            element.click.side_effect = lambda **kwargs: setattr(self, 'submits', self.submits + 1)
        return element


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr('career_agent.deck_browser.submit_enabled', lambda: True)
    store = setup(tmp_path)
    forms = [EmployerForm(key) for key in ('one','two')]
    by_page = {form.page: form for form in forms}
    for key, form in zip(('one','two'), forms):
        store.put(LOCAL_SCOPE, 'job', key, dict(url=form.url, title='Analyst', company='Example', fit_tier='fit'))
    browser = MagicMock()
    browser.contexts[0].pages = [form.page for form in forms]
    browser.contexts[0].new_page.return_value.url = "about:blank"
    chromium = MagicMock()
    chromium.connect_over_cdp.return_value = browser
    monkeypatch.setattr('playwright.sync_api.sync_playwright',
                        lambda: nullcontext(SimpleNamespace(chromium=chromium)))
    monkeypatch.setattr(applying, '_connection', lambda root: dict(endpoint='offline', mode='headless', pid=1))
    monkeypatch.setattr(applying, 'element_at', lambda page, index: by_page[page].element(index))
    monkeypatch.setattr(applying.time, 'sleep', lambda seconds: None)

    def generate(messages, tools, system, **kwargs):
        assert not json.loads(messages[0]['content'])['submission_authorized']
        assert 'submit_application' not in {tool['name'] for tool in tools}
        return SimpleNamespace(call_id='offline', blocks=[{
            'type':'tool_use','name':'advance_step','id':'open',
            'input':{'action':'click','target':0,'reason':'Open the employer form'},
        }])

    def prepare(key):
        result = applying.execute_application(store, LOCAL_SCOPE, key, max_turns=4,
                    provider_factory=lambda *args, **kwargs: SimpleNamespace(run_cap=1., generate=generate))
        assert result['report']['status'] == 'ready_for_review', result['report']
        assert not result['report']['submitted'] and not result['report']['submission_attempted']
        return next(row for row in review_queue(store, LOCAL_SCOPE) if row['job_id']==key)

    return store, forms, prepare


def test_preparation_stops_at_review_without_offering_or_dispatching_submit(workspace):
    store, forms, prepare = workspace
    one = prepare('one')
    assert forms[0].submits == 0 and not store.all(LOCAL_SCOPE, 'submission_attempt')
    assert not store.all(LOCAL_SCOPE, 'application_approval')
    with pytest.raises(ValueError, match='human approval'):
        applying.submit_approved_application(store, LOCAL_SCOPE, 'one', one['application_id'], one['draft_version'])
    assert forms[0].submits == 0


def test_one_human_approval_is_job_bound_and_dispatched_at_most_once(workspace, tmp_path):
    store, forms, prepare = workspace
    one, two = prepare('one'), prepare('two')
    client = TestClient(create_app(tmp_path))
    route = f"/applications/{one['application_id']}/approve"
    body = {'job_id':'one','draft_version':one['draft_version']}
    assert client.post(route, json={**body,'job_id':'two'}).status_code == 409
    assert client.post(route, json={**body,'draft_version':two['draft_version']}).status_code == 409
    assert not store.all(LOCAL_SCOPE,'application_approval')

    forms[0].page.screenshot.side_effect = lambda path, **kwargs: Path(path).write_bytes(b'fixture screenshot')
    result = client.post(route, json=body)
    assert result.status_code == 200 and result.json()['submitted'], result.text
    saved = store.get(LOCAL_SCOPE,'application_approval',one['application_id'])
    assert saved['approved_at'] and saved['approved_by'] == LOCAL_SCOPE
    assert saved['job_id']=='one' and saved['draft_version']==body['draft_version']
    assert client.post(route, json=body).status_code == 409
    with pytest.raises(ValueError, match='human approval'):
        applying.submit_approved_application(store, LOCAL_SCOPE, 'two', two['application_id'], one['draft_version'])
    assert [form.submits for form in forms] == [1,0]
    assert store.get(LOCAL_SCOPE,'submission_attempt',one['application_id'])['status']=='confirmed'
    assert not store.get(LOCAL_SCOPE,'submission_attempt',two['application_id'])
    receipt, = store.all(LOCAL_SCOPE, 'submission_receipt')
    assert receipt['application_id'] == one['application_id']
    assert receipt['approved_at'] == saved['approved_at'] < receipt['dispatched_at']
    assert receipt['final_status'] == 'submitted' and receipt['evidence']['text'] == forms[0].body
    assert receipt['fields'][0]['approved_value'] == receipt['fields'][0]['readback_value'] == forms[0].name
    draft = store.get(LOCAL_SCOPE, 'application_review', one['application_id'])
    assert receipt['attachments'][0]['sha256'] == draft['resume_sha256']
    assert receipt['screenshot']['sha256']
    assert (tmp_path / 'submission-receipts' / (receipt['id'] + '.png')).read_bytes() == b'fixture screenshot'
    assert [r['job_id'] for r in client.get('/state').json()['application_reviews']] == ['two']


def test_changed_form_and_refreshed_packet_cannot_use_old_approval(workspace, tmp_path):
    store, forms, prepare = workspace
    review = prepare('one')
    app_id = review['application_id']
    forms[0].name = 'Unexpected Name'
    client = TestClient(create_app(tmp_path))
    response = client.post(f'/applications/{app_id}/approve',
                           json={'job_id':'one','draft_version':review['draft_version']})
    assert response.status_code == 409
    assert forms[0].submits == 0 and not store.all(LOCAL_SCOPE, 'submission_attempt')
    packet = store.get(LOCAL_SCOPE, 'application', app_id)
    assert client.post(f'/applications/{app_id}/refresh',json={'expected_version':packet['version']}).status_code==200
    assert current_draft(store, LOCAL_SCOPE,'one',app_id) is None
    with pytest.raises(ValueError, match='human approval'):
        applying.submit_approved_application(store, LOCAL_SCOPE, 'one', app_id, review['draft_version'])


def test_receipt_survives_page_closing_after_confirmation(workspace, tmp_path):
    store, forms, prepare = workspace
    review = prepare('one')
    form = forms[0]
    def closing_page(script, *args):
        if script == 'window.__careerSubmitOnce=false':
            raise RuntimeError('Employer tab closed')
        return form.evaluate(script, *args)
    form.page.evaluate.side_effect = closing_page
    response = TestClient(create_app(tmp_path)).post(f"/applications/{review['application_id']}/approve",
                        json={'job_id':'one', 'draft_version':review['draft_version']})
    assert response.status_code == 200 and response.json()['status'] == 'submitted'
    assert store.get(LOCAL_SCOPE, 'submission_attempt', review['application_id'])['status'] == 'confirmed'
    assert form.submits == 1


def test_post_submit_verification_waits_for_user_even_on_a_thank_you_page(workspace, tmp_path):
    store, forms, prepare = workspace
    review = prepare('one')
    form = forms[0]
    form.page.inner_text.side_effect = lambda selector: (
        'Thank you for applying! Enter the security code to confirm your application.'
        if form.submits else form.body)
    response = TestClient(create_app(tmp_path)).post(f"/applications/{review['application_id']}/approve",
                        json={'job_id':'one', 'draft_version':review['draft_version']})
    assert response.status_code == 200
    assert response.json()['status'] == 'verification_required' and not response.json()['submitted']
    attempt = store.get(LOCAL_SCOPE, 'submission_attempt', review['application_id'])
    assert attempt['status'] == 'verification_pending' and form.submits == 1
    receipt, = store.all(LOCAL_SCOPE, 'submission_receipt')
    assert receipt['final_status'] == 'verification_required' and not receipt['evidence']


def test_sources_and_account_permissions_are_absent_from_entry_points(tmp_path):
    client = TestClient(create_app(tmp_path))
    schemas = client.get('/openapi.json').json()['components']['schemas']
    for route, schema in [('/runs','RunRequest'),('/journeys','JourneyRequest'),('/campaigns','CampaignRequest')]:
        options = schemas[schema]['properties']['source']
        assert options['enum'] == ['web','greenhouse'] and options['default']=='web'
        assert client.post(route,json={'source':'linkedin_browser'}).status_code == 422
    for flag in ['authorize_accounts','authorize_submission']:
        assert client.post('/journeys',json={flag:True}).status_code == 422
    assert 'authorize_accounts' not in inspect.signature(applying.execute_application).parameters
    assert find_spec('career_agent.application_accounts') is None
    assert find_spec('career_agent.application_verification') is None
    for host in ['linkedin.com','www.linkedin.com','uk.linkedin.com']:
        with pytest.raises(ValueError):
            applying.destination(f'https://{host}/jobs/view/123')


def test_active_approval_cannot_be_used_for_another_job_or_two_claims(workspace, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from career_agent.application_approvals import claim_approved_attempt

    store, forms, prepare = workspace
    one, two = prepare('one'), prepare('two')
    # Pause after the human endpoint has recorded approval, before browser dispatch.
    monkeypatch.setattr('career_agent.api.submit_approved_application', lambda *args: {})
    response = TestClient(create_app(tmp_path)).post(f"/applications/{one['application_id']}/approve",
                        json={'job_id':'one','draft_version':one['draft_version']})
    assert response.status_code == 200
    assert not claim_approved_attempt(store, LOCAL_SCOPE, 'two', one['application_id'], one['draft_version'])
    assert not claim_approved_attempt(store, LOCAL_SCOPE, 'two', two['application_id'], one['draft_version'])
    with pytest.raises(ValueError, match='human approval'):
        applying.submit_approved_application(store, LOCAL_SCOPE, 'two', two['application_id'], two['draft_version'])

    def claim(_):
        return claim_approved_attempt(store, LOCAL_SCOPE, 'one', one['application_id'], one['draft_version'])

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(claim, range(2))) == [False, True]
    assert [a['id'] for a in store.all(LOCAL_SCOPE,'submission_attempt')] == [one['application_id']]
    assert [form.submits for form in forms] == [0,0]


@pytest.mark.parametrize(('text','kind','status'), [
    ('Enter the verification code sent to your email','text','verification_required'),
    ('Employer sign in','password','blocked'),
])
def test_account_and_verification_pages_stop_before_model_actions(workspace, text, kind, status):
    store, forms, _ = workspace
    form = forms[0]
    evaluate = form.evaluate

    def handoff_page(script, *args):
        if script == applying.OBSERVE:
            return dict(url=form.url, title='Example', text=text, controls=[control(0,'Authentication','input',kind)])
        return evaluate(script, *args)

    form.page.evaluate.side_effect = handoff_page
    provider = SimpleNamespace(run_cap=1., generate=lambda *a, **kw: pytest.fail('Unexpected model action'))
    result = applying.execute_application(store, LOCAL_SCOPE, 'one', provider_factory=lambda *a, **kw: provider)
    assert result['report']['status'] == status
    assert result['report']['steps'] == [] and not store.all(LOCAL_SCOPE,'submission_attempt')
    assert not store.all(LOCAL_SCOPE, 'application_approval')


def test_failed_click_does_not_claim_dispatch(workspace, tmp_path, monkeypatch):
    store, forms, prepare = workspace
    review = prepare('one')
    original = forms[0].element

    def disabled(index):
        element = original(index)
        if index == 3:
            element.click.side_effect = RuntimeError('Button disabled')
        return element

    monkeypatch.setattr(forms[0], 'element', disabled)
    response = TestClient(create_app(tmp_path)).post(f"/applications/{review['application_id']}/approve",
                    json={'job_id': 'one', 'draft_version': review['draft_version']})
    assert response.json()['status'] == 'submission_uncertain'
    receipt, = store.all(LOCAL_SCOPE, 'submission_receipt')
    assert not forms[0].submits and not receipt['submit_clicked'] and receipt['dispatched_at'] is None


@pytest.mark.parametrize('mode', ['blank', 'text'])
def test_saved_pdf_is_attached_without_invoking_a_model_and_review_expires(workspace, monkeypatch, mode):
    from career_agent.letter_policy import LetterChoice, save_choice

    store, forms, _ = workspace
    form = forms[0]
    form.open = True
    policy = save_choice(store, LOCAL_SCOPE, LetterChoice(mode=mode, text='For {role} at {company}. {name}'))
    store.put(LOCAL_SCOPE, 'job_answers', 'one', {'answers': {'Cover  Letter *': 'Old letter.'}})
    if mode == 'text':
        monkeypatch.setattr(applying, 'selected_pdf', lambda *_: pytest.fail('Text field requested a PDF'))
    evaluate = form.evaluate

    def with_letter(script, *args):
        result = evaluate(script, *args)
        if script == applying.OBSERVE:
            tag, kind = ('input', 'file') if mode == 'blank' else ('textarea', 'textarea')
            result['controls'].append(control(4, 'Cover letter', tag, kind, required=True))
            if mode == 'text' and not letter.input_value():
                result['controls'].pop(2)
        return result
    form.page.evaluate.side_effect = with_letter
    uploaded = []
    def attach(path, **kwargs):
        uploaded.append(Path(path).read_bytes())
        form.filename += ' ' + Path(path).name
    letter = MagicMock()
    letter.evaluate.return_value = "cover-letter.pdf"
    letter.input_value.return_value = ''
    letter.fill.side_effect = lambda value, **kw: setattr(letter.input_value, 'return_value', value)
    letter.set_input_files.side_effect = attach
    letter.evaluate_handle.return_value.as_element.return_value = None
    monkeypatch.setattr(applying, 'element_at', lambda page, i: letter if i == 4 else form.element(i))
    provider = MagicMock(return_value=SimpleNamespace(generate=MagicMock()))
    result = applying.execute_application(store, LOCAL_SCOPE, 'one', max_turns=4, provider_factory=provider)
    provider.return_value.generate.assert_not_called()
    assert result['report']['status'] == 'ready_for_review', result['report']
    assert not form.submits
    if mode == 'blank':
        assert uploaded == [policy.pdf(store)]
    else:
        assert not uploaded and letter.input_value() == 'For Analyst at Example. {name}'
    assert len(review_queue(store, LOCAL_SCOPE)) == 1
    save_choice(store, LOCAL_SCOPE, LetterChoice(mode='none'))
    assert not review_queue(store, LOCAL_SCOPE)
    applying.execute_application(store, LOCAL_SCOPE, 'one', max_turns=0, provider_factory=provider)
    form.page.close.assert_called_once()

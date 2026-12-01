import hashlib
import json
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from career_agent.api import create_app, LOCAL_SCOPE
from career_agent.apply_deck import decide, enqueue_prep, execute_deck, deck
from career_agent.ats_drafting import Draft
from career_agent.ats_schema import FormField, parse_posting
from career_agent.deck_answers import draft_answers, load_profile
from career_agent.deck_browser import fill_approved
from career_agent.deck_offline import fixture_schema, local_form, offline_services, seed
from career_agent.deck_writing import letter_pdf, write_materials
from career_agent.finder.backlog import Backlog
from career_agent.finder.employer_url import destination
from career_agent.store import Store
from career_agent.worker import tick

SCOPE = LOCAL_SCOPE
URL = 'https://job-boards.greenhouse.io/example/jobs/1'


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / 'deck-offline')
    Backlog(s, SCOPE)
    seed(s, SCOPE)
    return s


def field(label, kind='text', **kwargs):
    return FormField(id=label, name=label, label=label, type=kind, raw_type=kind,
                     required=kwargs.pop('required', True), **kwargs)


@pytest.mark.parametrize('url,ats', [(URL,'greenhouse'), ('https://jobs.lever.co/demo/id','lever'),
    ('https://jobs.ashbyhq.com/demo/00000000-0000-0000-0000-000000000001','ashby'),
    ('https://demo.wd1.myworkdayjobs.com/jobs','workday'), ('https://demo.icims.com/jobs','icims'),
    ('https://jobs.smartrecruiters.com/demo','smartrecruiters'), ('https://example.org/jobs','other')])
def test_resolve_only_one_request(url, ats):
    calls = []
    def handle(request):
        calls.append((request.method, str(request.url)))
        return httpx.Response(307, headers={'location': url + '?utm_source=f&job=12'})
    assert destination('https://freehire.me/jobs/demo', transport=httpx.MockTransport(handle)) == {
        'employer_url': url + '?job=12', 'ats': ats}
    assert calls == [('GET','https://freehire.me/api/v1/go/demo')]


def test_profile_policies(store):
    root = store.app_path.parent
    pdf = root / 'base.pdf'
    pdf.write_bytes(letter_pdf('Sample'))
    (root / 'apply-profile.json').write_text(json.dumps(dict(first_name='Example', location=None, linkedin_url=None,
        work_authorized_us=True, needs_sponsorship=False, resume_pdf=str(pdf))))
    profile, files, cfg = load_profile(store, SCOPE, date(2026, 12, 20))
    options = [dict(value='decline',label='Prefer not to say'),dict(value='other',label='Other')]
    fields = [field('Are you legally authorized to work in the US?'),
              field('Will you now or in the future require sponsorship for employment visa status?'),
              field('Desired salary'),field('Start date','date'),field('Gender', 'single_select', options=options, survey=True),
              field('Ethnicity','single_select', options=options, survey=True, required=False),
              field('I agree to the terms','boolean'),field('City'), field('Resume','file', file_upload=True)]
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields': fields, 'locations':['United States']})
    job = dict(company='Example Studio', salary='USD 90000–120000 year')
    answers, _ = draft_answers(store, SCOPE, form, job, profile, files, cfg)
    assert [a.value for a in answers.values()] == ['Yes','No',job['salary'],'2027-01-03','decline',None,None,None,'resume']
    assert 'advertised' in answers['Desired salary'].reason
    job['salary'] = None
    answers, _ = draft_answers(store, SCOPE, form, job, profile, files, cfg)
    assert answers['Desired salary'].value is None and answers['Desired salary'].needs_review


def test_grounded_batch_and_cost(store):
    enqueue_prep(store, SCOPE, 1)
    run = store.claim()
    _, fake, _ = offline_services()
    calls = []
    def call(step, context):
        calls.append(step.name)
        charge = store.reserve(SCOPE, run['id'], .01, 1, .02)
        store.settle(SCOPE, charge, .005)
        if step.name == 'draft_apply_card':
            data = fake(step, context)
            data['responses'] = [dict(field_id='Describe a project', answer=dict(text='I invented a rocket.',
                                  fact_ids=['sample-tool']))]
            return data
        return {'supported_indices':[u['index'] for u in context['units'] if 'rocket' not in u['text']]}
    def reader(posting):
        form = fixture_schema(posting)
        form.fields.append(field('Describe a project','textarea'))
        return form
    card = execute_deck(store, run, reader=reader, call=call)
    assert card['status'] == 'needs_you' and card['cost_usd'] == .01 and card['letter']
    assert card['answers']['Describe a project']['value'] is None
    assert calls == ['draft_apply_card','check_apply_card']
    decide(store, SCOPE, 1, action='accept', version=card['version'], edits={'Describe a project':'Built a reporting tool.'})
    form = reader(parse_posting(URL))
    profile, files, cfg = load_profile(store, SCOPE)
    answers, remaining = draft_answers(store, SCOPE, form, {'company':'Another Studio'},profile,files,cfg)
    assert answers['Describe a project'].source == 'answer memory' and not remaining


@pytest.mark.parametrize('enabled,status', [(False,'dry_run_filled'),(True,'submitted')])
def test_browser_against_local_employer(store, monkeypatch, enabled, status):
    if enabled:
        monkeypatch.setenv('CAREER_ALLOW_SUBMIT','1')
    else:
        monkeypatch.delenv('CAREER_ALLOW_SUBMIT', raising=False)
    root = store.app_path.parent
    pdf = root / 'base.pdf'
    pdf.write_bytes(letter_pdf('Sample resume'))
    form = fixture_schema(parse_posting(URL))
    draft = Draft(answers={'first':{'value':'Example'}, 'resume':{'value':'resume'}},
                  field_coverage=1, required_fields=1, answered_required=1)
    with local_form() as (url, activity):
        form.apply_url = url
        result = fill_approved(form, draft, {'resume':pdf}, {'resume':hashlib.sha256(pdf.read_bytes()).hexdigest()},
                               'Example Studio', root/'shot.png', authorized=True)
        assert result['status'] == status, result
        assert sorted(activity) == (['POST','click'] if enabled else [])
    assert [f['status'] for f in result['readback']] == ['filled','filled']
    assert (root/'shot.png').read_bytes().startswith(b'\x89PNG')


def test_yes_batch_manual_and_no_reason(store):
    with store.db() as db:
        db.execute("""UPDATE finder_jobs SET posting=json_set(posting,'$.url','https://demo.icims.com/job/1')""")
    client = TestClient(create_app(store.app_path.parent))
    assert client.get('/apply-deck').json()['unprepared'] == 1
    assert client.post('/apply-deck/prepare').json() == {'queued':1}
    client.post('/finder/jobs/1/feedback', json={'feedback':'yes'}).raise_for_status()
    assert len(store.runs(SCOPE)) == 1
    assert tick(store)[0]
    card, = deck(store,SCOPE)['cards']
    assert card['status'] == 'unsupported' and card['cost_usd'] == 0
    client.post('/apply-deck/1/decision', json=dict(action='reject',version=card['version'],note='Location')).raise_for_status()
    with store.db() as db:
        assert tuple(db.execute('SELECT status,note FROM finder_jobs').fetchone()) == ('skipped','Location')
    assert client.get('/apply-deck/activity').json()['current'] == {'rejected_by_user':1}


def test_offline_worker_and_tracker(store):
    client = TestClient(create_app(store.app_path.parent))
    enqueue_prep(store, SCOPE, 1, offline=True)
    assert tick(store)[0]
    card, = client.get('/apply-deck').json()['cards']
    decision = dict(action='accept', version=card['version'], letter='Edited sample letter.')
    client.post('/apply-deck/1/decision',json=decision).raise_for_status()
    assert client.post('/apply-deck/1/decision',json=decision).status_code == 409
    assert tick(store)[0]
    assert client.get('/apply-deck/1/screenshot').content.startswith(b'\x89PNG')
    row, = client.get('/apply-deck/activity').json()['daily']
    assert row['dry_run_filled'] == 1 and row['submitted'] == 0


def test_older_freehire_job_is_resolved_once_and_cached(store):
    calls = []
    def redirect(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={'location':URL + '?utm_source=freehire.me'})
    backlog = Backlog(store, SCOPE)
    with store.db() as db:
        db.execute("""UPDATE finder_jobs SET posting=json_set(posting,'$.url','https://freehire.me/jobs/old')""")
    for _ in range(2):
        resolved = backlog.resolve(1, transport=httpx.MockTransport(redirect))
        assert resolved['ats'] == 'greenhouse' and resolved['employer_url'] == URL
    assert calls == ['https://freehire.me/api/v1/go/old']


def test_duplicate_notice_and_personal_required_override(store, monkeypatch):
    monkeypatch.setenv('CAREER_ALLOW_SUBMIT','1')
    store.put(SCOPE,'application','earlier',dict(job={'company':'Example Studio'},accepted_at='2026-05-01',
              status='dry_run_filled',events=[]))
    enqueue_prep(store,SCOPE,1)
    def schema(posting):
        form = fixture_schema(posting)
        form.fields.append(field('I agree to the terms','boolean'))
        return form
    card = execute_deck(store,store.claim(),reader=schema,call=offline_services()[1])
    assert card['missing'] == [['I agree to the terms']]
    assert deck(store,SCOPE)['cards'][0]['already_applied'] == '2026-05-01'
    with pytest.raises(ValueError,match='required'):
        decide(store,SCOPE,1,action='accept',version=card['version'],live=True)
    accepted = decide(store,SCOPE,1,action='accept',version=card['version'],anyway=True,live=True)
    assert not accepted['authorized_submit']
    def fill(form, *args, **kwargs):
        with local_form() as (url, activity):
            result = fill_approved(form.model_copy(update={'apply_url':url}), *args, **kwargs)
            assert not activity
            return result
    result = execute_deck(store,store.claim(), reader=schema, filler=fill)
    assert result['status'] == 'needs_manual' and result['screenshot']


def test_echo_rule_and_partial_provider_failure_preserve_review(store):
    _, fake, _ = offline_services()
    letter, _, _, flags = write_materials(fake, {'description':'I built a sample reporting tool.'},
        [{'id':'sample-tool','quote':'Built a sample reporting tool.'}], [])
    assert not letter and any('failed' in f for f in flags)
    def unavailable(*_):
        from career_agent.providers import BudgetStop
        raise BudgetStop('Fake cap exhausted.')
    enqueue_prep(store, SCOPE, 1)
    result = execute_deck(store, store.claim(), reader=fixture_schema, call=unavailable)
    assert result['answers']['first']['value'] == 'Example'
    assert not result['letter'] and any('BudgetStop' in f for f in result['flags'])


def test_finder_yes_enqueues_once_and_save_edits_survives_reload(store):
    client = TestClient(create_app(store.app_path.parent))
    for _ in range(2):
        client.post('/finder/jobs/1/feedback', json={'feedback':'yes','note':'Good fit'}).raise_for_status()
    assert len(store.runs(SCOPE)) == 1
    card = execute_deck(store,store.claim(),reader=fixture_schema,call=offline_services()[1])
    client.post('/apply-deck/1/decision', json={'action':'save','version':card['version'],
                'edits':{'first':'Sample'},'letter':'A reviewed example.'}).raise_for_status()
    reloaded, = client.get('/apply-deck').json()['cards']
    assert reloaded['answers']['first']['value'] == 'Sample' and reloaded['letter'] == 'A reviewed example.'
    assert len(store.runs(SCOPE)) == 1


def test_uploaded_letter_satisfies_an_unmounted_alternative(store):
    form = fixture_schema(parse_posting(URL))
    form.fields.extend([field('cover_letter', 'file', file_upload=True, alternative_group='letter'),
                        field('cover_letter_text', 'textarea', alternative_group='letter')])
    path = store.app_path.parent / 'letter.pdf'
    path.write_bytes(letter_pdf('A reviewed letter.'))
    draft = Draft(answers={'first':{'value':'Example'},'resume':{}, 'cover_letter':{'value':'cover_letter'},
                           'cover_letter_text':{'value':'A reviewed letter.','reason':'Reviewed letter.'}},
                  field_coverage=1, required_fields=2, answered_required=2)
    with local_form() as (url, activity):
        result = fill_approved(form.model_copy(update={'apply_url':url}), draft, {'cover_letter':path},
                               {'cover_letter':hashlib.sha256(path.read_bytes()).hexdigest()},
                               'Example Studio', store.app_path.parent / 'result.png')
        assert result['status'] == 'dry_run_filled' and not activity
        assert [(f['id'],f['status']) for f in result['readback'][-2:]] == [
            ('cover_letter','filled'),('cover_letter_text','blank')]

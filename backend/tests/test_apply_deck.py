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
    assert [a.value for a in answers.values()] == ['Yes','No','$90,000–$120,000','2027-01-03','decline',None,None,None,'resume']
    assert 'advertised' in answers['Desired salary'].reason
    job['salary'] = None
    answers, _ = draft_answers(store, SCOPE, form, job, profile, files, cfg)
    assert answers['Desired salary'].value is None and answers['Desired salary'].needs_review


@pytest.mark.parametrize('sponsor', [False,True])
def test_short_eligibility_questions_follow_private_profile(store,sponsor):
    (store.app_path.parent / 'apply-profile.json').write_text(json.dumps(dict(
        work_authorized_us=not sponsor, needs_sponsorship=sponsor)))
    profile, files, cfg = load_profile(store,SCOPE)
    sponsors = ['Will you now or in the future require sponsorship?', 'Do you require sponsorship?',
                'Will you require visa sponsorship?', 'Will you need visa sponsorship now or in the future?']
    auth = ['Are you legally authorized to work in the US?', 'Are you currently authorised to work in the U.S.A.?',
            'Do you have the legal right to work in the United States?']
    options = [dict(value='1',label='Yes'),dict(value='0',label='No')]
    form = fixture_schema(parse_posting(URL)).model_copy(update={
        'fields':[field(label,'single_select',options=options) for label in sponsors+auth], 'locations':['Remote']})
    answers, _ = draft_answers(store,SCOPE,form,dict(company='Example',location='United States'),profile,files,cfg)
    assert [answers[k].value for k in sponsors] == [str(int(sponsor))]*len(sponsors)
    assert [answers[k].value for k in auth] == [str(int(not sponsor))]*len(auth)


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
    assert card['letter'].startswith('Dear Example Studio hiring team,\n\nThe Engineer role at Example Studio')
    assert card['letter'].endswith('Best regards,\nExample') and 170 <= len(card['letter'].split()) <= 280
    assert card['answers']['Describe a project']['value'] is None
    assert calls == ['draft_apply_card','check_apply_card']
    decide(store, SCOPE, 1, action='accept', version=card['version'], edits={'Describe a project':'Built a reporting tool.'})
    form = reader(parse_posting(URL))
    profile, files, cfg = load_profile(store, SCOPE)
    answers, remaining = draft_answers(store, SCOPE, form, {'company':'Another Studio'},profile,files,cfg)
    assert answers['Describe a project'].source == 'answer memory' and not remaining


@pytest.mark.parametrize('required', [False,True])
def test_motivation_draft_is_cited_checked_and_marked_for_review(store, required):
    enqueue_prep(store, SCOPE, 1)
    question = 'In 2-3 sentences, why does this specific role at Example Studio interest you?'
    def schema(posting):
        form = fixture_schema(posting)
        form.fields.append(field(question, 'textarea', required=required))
        return form
    card = execute_deck(store,store.claim(),reader=schema,call=offline_services()[1])
    answer = card['answers'][question]
    assert answer['source'] == 'model draft' and answer['needs_review']
    assert answer['value'].count('.') == 2 and answer['evidence'][0]['id'] == 'sample-tool'


@pytest.mark.parametrize('site,question', [
    ('Greater San Francisco Area', 'Will you now, or in the future, require visa sponsorship to work for Example Studio?'),
    ('New York City, NY', 'Will you now or in the future require sponsorship for employment (H1B, Visa, OPT, etc)?')])
def test_scoped_sponsorship_and_compensation(store, site, question):
    (store.app_path.parent / 'apply-profile.json').write_text('{"work_authorized_us":true,"needs_sponsorship":false}')
    profile, files, cfg = load_profile(store, SCOPE)
    salary = "What annual compensation range are you hoping for in this role (base, plus variable if it applies)?"
    fields = [field(question, 'single_select', options=[dict(value='1',label='Yes'),dict(value='0',label='No')]),
              field(salary)]
    form = fixture_schema(parse_posting(URL)).model_copy(update={'fields':fields,'locations':[site]})
    answers, _ = draft_answers(store,SCOPE,form,dict(company='Example Studio',salary='USD 240000–260000/year'),
                               profile,files,cfg)
    assert answers[question].value == '0'
    assert answers[salary].value == '$240,000–$260,000'
    answers, _ = draft_answers(store,SCOPE,form,dict(company='Example Studio',
                               description='Annual compensation: USD 240000–260000/year.'),profile,files,cfg)
    assert answers[salary].value == '$240,000–$260,000'


@pytest.mark.parametrize('enabled,status', [(False,'dry_run_filled'),(True,'submitted')])
def test_browser_against_local_employer(store, monkeypatch, enabled, status):
    if enabled:
        monkeypatch.setattr('career_agent.deck_browser.submit_enabled', lambda: True)
    else:
        assert not __import__('career_agent.deck_browser', fromlist=['submit_enabled']).submit_enabled()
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
    upload = result['readback'][1]
    assert upload['value'] == (['base.pdf'] if enabled else ['dry-run-resume.pdf'])
    assert len(upload['sha256']) == 64 and (upload['sha256'] == hashlib.sha256(pdf.read_bytes()).hexdigest()) == enabled
    assert (root/'shot.png').read_bytes().startswith(b'\x89PNG')


def test_placeholder_files_and_disabled_uploads(store,monkeypatch,tmp_path):
    from pypdf import PdfReader
    from career_agent.deck_browser import dry_run_attachments
    form = fixture_schema(parse_posting(URL))
    form.fields.append(field('Cover letter','file',file_upload=True))
    draft = Draft(answers={'first':{'value':'Example'},'resume':{'value':'resume'},
                           'Cover letter':{'value':'upload-custom'}},field_coverage=1,required_fields=2,answered_required=2)
    _, files, hashes = dry_run_attachments(form,draft,tmp_path,True)
    for key, kind in [('resume','resume'),('upload-custom','cover letter')]:
        pdf = PdfReader(files[key])
        assert len(pdf.pages) == 1 and pdf.pages[0].extract_text().strip() == f'Placeholder {kind} - dry run'
        assert hashlib.sha256(files[key].read_bytes()).hexdigest() == hashes[key]
    monkeypatch.setenv('CAREER_DRY_RUN_PLACEHOLDER_FILES','0')
    monkeypatch.setattr('career_agent.deck_browser.submit_enabled',lambda:True)
    with local_form() as (url,activity):
        form.apply_url = url
        result = fill_approved(form,draft,{'resume':tmp_path/'unused.pdf'}, {}, 'Example',tmp_path/'skip.png',authorized=False)
        assert result['status'] == 'needs_manual' and result['attachment_mode'] == 'skipped' and not activity
        assert all(not row.get('sha256') for row in result['readback'])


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
    monkeypatch.setattr('career_agent.apply_deck.submit_enabled', lambda: True)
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
            verified = kwargs['verify_schema']()
            kwargs['verify_schema'] = lambda: verified.model_copy(update={'apply_url':url})
            result = fill_approved(form.model_copy(update={'apply_url':url}), *args, **kwargs)
            assert not activity
            return result
    result = execute_deck(store,store.claim(), reader=schema, filler=fill)
    assert result['status'] == 'needs_manual' and result['screenshot']


def test_echo_rule_and_partial_provider_failure_preserve_review(store):
    _, fake, _ = offline_services()
    letter, _, _, flags = write_materials(fake, {'company':'Example Studio','title':'Engineer',
        'description':'One example I could bring to that discussion is a reporting tool I put together.'},
        [{'id':'sample-tool','quote':'Built a sample reporting tool.'}], [])
    assert letter and any('copied from the posting' in f for f in flags)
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
    assert 'cover_letter' not in card['files']
    client.post('/apply-deck/1/decision', json={'action':'save','version':card['version'],
                'edits':{'first':'Sample'},'letter':'A reviewed example.'}).raise_for_status()
    reloaded, = client.get('/apply-deck').json()['cards']
    assert reloaded['answers']['first']['value'] == 'Sample' and reloaded['letter'] == 'A reviewed example.'
    assert len(store.runs(SCOPE)) == 1
    accepted = decide(store,SCOPE,1,action='accept',version=reloaded['version'])
    from pypdf import PdfReader
    assert PdfReader(accepted['files']['cover_letter']).pages[0].extract_text().strip() == 'A reviewed example.'


def test_targeted_repair_and_recheck_preserve_resume_phrases():
    job = dict(company='Example Studio', title='Engineer', description='Develop analytical software.')
    quote = 'I designed a reporting tool for fictional inventory records.'
    motivation = field('Why does this role interest you?', 'textarea')
    fake = offline_services()[1]
    steps = []
    def call(step, context):
        steps.append(step.name)
        if step.name == 'draft_apply_card':
            data = fake(step,context)
            data['paragraphs'][1]['sentences'][0]['text'] = quote
            data['responses'][0]['answer'] = dict(text='I was the director.',fact_ids=[])
            return data
        if step.name == 'check_apply_card':
            failed = [u for u in context['units'] if u['local_issue']]
            assert len(failed) == 1 and failed[0]['target'] == motivation.id
            assert any(u['text'] == quote and not u['local_issue'] for u in context['units'])
            return dict(supported_indices=[u['index'] for u in context['units'] if not u['local_issue']],
                        repairs=[dict(index=failed[0]['index'],reason='Missing citation.',fact_ids=['sample-tool'],
                                      text='The analytics work interests me. I built a reporting tool for inventory.')])
        repaired, = context['units']
        assert repaired['target'] == motivation.id
        return dict(supported_indices=[repaired['index']])
    letter, answers, citations, flags = write_materials(call,job,[dict(id='sample-tool',quote=quote)],[motivation],'Example')
    assert quote in letter and not flags and answers[motivation.id].value.startswith('The analytics')
    assert steps == ['draft_apply_card','check_apply_card','recheck_apply_card']


def test_failed_recheck_keeps_editable_motivation_and_letter():
    question = field('Why does this role interest you?', 'textarea')
    job = dict(company='Example Studio',title='Engineer',description='Develop analytical software.')
    fake = offline_services()[1]
    def call(step,context):
        if step.name == 'draft_apply_card':
            data = fake(step,context)
            data['paragraphs'] = data['paragraphs'][:1]
            return data
        if step.name == 'check_apply_card':
            return dict(supported_indices=[], repairs=[dict(index=r['index'],reason='Missing evidence.',
                        text=r['text'],fact_ids=['sample-tool']) for r in context['units']])
        raise ValueError('Fixture reviewer unavailable')
    letter, answers, _, flags = write_materials(call,job,[dict(id='sample-tool',quote='Sample tool')],[question])
    assert letter.startswith('Dear Example Studio') and any('sentence 1' in msg for msg in flags)
    assert answers[question.id].value and answers[question.id].needs_review
    assert 'unavailable' in answers[question.id].reason


def test_refresh_requires_new_review_and_status_excludes_hidden(store, monkeypatch, capsys):
    from career_agent.apply_deck import main
    enqueue_prep(store,SCOPE,1,offline=True)
    card = execute_deck(store,store.claim())
    decide(store,SCOPE,1,action='accept',version=card['version'])
    finished = execute_deck(store,store.claim())
    assert finished['status'] == 'dry_run_filled'
    assert enqueue_prep(store,SCOPE,1,offline=True)['version'] == finished['version']
    queued = enqueue_prep(store,SCOPE,1,refresh=True,offline=True)
    assert queued['status'] == 'preparing' and queued['prep_run_id'] != card['prep_run_id']
    fresh = execute_deck(store,store.claim())
    assert fresh['status'] == 'ready'
    with pytest.raises(ValueError,match='changed'):
        decide(store,SCOPE,1,action='accept',version=card['version'])
    hidden = field('hidden tracking field','hidden')
    fresh['form']['fields'].append(hidden.model_dump())
    store.put(SCOPE,'apply_card','finder-1',fresh)
    monkeypatch.setenv('CAREER_DATA_DIR',str(store.app_path.parent.parent))
    monkeypatch.setattr('sys.argv',['deck','status','1','--offline'])
    main()
    summary = json.loads(capsys.readouterr().out)['cards'][0]
    assert [f['id'] for f in summary['questions']] == ['first','resume'] and not summary['missing']


@pytest.mark.parametrize('flags,remember', [([],False),(['--no-remember'],False),(['--remember'],True)])
def test_cli_operator_edits_are_private_to_one_card_by_default(store, monkeypatch, flags, remember):
    from career_agent.apply_deck import main
    monkeypatch.setenv('CAREER_DATA_DIR',str(store.app_path.parent.parent))
    enqueue_prep(store,SCOPE,1,offline=True)
    execute_deck(store, store.claim())
    monkeypatch.setattr('sys.argv',['deck','accept','1','--offline','--edits','{"first":"Test Placeholder"}',*flags])
    main()
    assert store.get(SCOPE,'apply_card','finder-1')['answers']['first']['value'] == 'Test Placeholder'
    entries = store.all(SCOPE,'apply_answer')
    assert [e['answer'] for e in entries] == (['Test Placeholder'] if remember else [])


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

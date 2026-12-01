import hashlib
import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from career_agent.api import create_app, LOCAL_SCOPE
from career_agent.apply_deck import decide, enqueue_prep, execute_deck, deck
from career_agent.ats_drafting import Draft
from career_agent.ats_schema import ApplicationForm, FormField, parse_posting
from career_agent.deck_answers import draft_answers, load_profile, memory_key
from career_agent.deck_browser import fill_approved
from career_agent.deck_offline import fixture_schema, fixture_with_letter, local_form, offline_services, seed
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
        form = fixture_with_letter(posting)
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
        form.fields.append(field('I agree to binding arbitration','boolean'))
        return form
    card = execute_deck(store,store.claim(),reader=schema,call=offline_services()[1])
    assert card['missing'] == [['I agree to binding arbitration']]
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
    result = execute_deck(store, store.claim(), reader=fixture_with_letter, call=unavailable)
    assert result['answers']['first']['value'] == 'Example'
    assert not result['letter'] and any('BudgetStop' in f for f in result['flags'])


def test_finder_yes_enqueues_once_and_save_edits_survives_reload(store):
    client = TestClient(create_app(store.app_path.parent))
    for _ in range(2):
        client.post('/finder/jobs/1/feedback', json={'feedback':'yes','note':'Good fit'}).raise_for_status()
    assert len(store.runs(SCOPE)) == 1
    card = execute_deck(store,store.claim(),reader=fixture_with_letter,call=offline_services()[1])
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
    assert [f['id'] for f in summary['questions']] == ['first','resume','cover_letter'] and not summary['missing']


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


TEMPLATE = """Hello {company},

Regarding {role}. What stands out to me is {reason}.

{proof}

Regards,
{name}

## Proof points
- first: I made a demo calendar.
- report: I built  12 reports: the {role} placeholder in the sample is literal.
- books: I designed the neighborhood book exchange calendar.
"""
SELECTION = dict(reason='turning complex usage data into clear recommendations that help customer support teams decide '
                        'which training materials to revise and where new guidance could reduce confusion', proof_id='report')


@pytest.mark.parametrize('kind', ['file', 'textarea', 'text'])
def test_template_slots_proof_and_edit(store, kind):
    (store.app_path.parent / 'letter-template.md').write_text(TEMPLATE)
    (store.app_path.parent / 'apply-profile.json').write_text('{"first_name":"Sample","last_name":"Applicant"}')
    with store.db() as db:
        db.execute('DELETE FROM profile_facts')
    calls = []
    def call(step, context):
        calls.append(step.name)
        assert step.model_key == 'CAREER_COVER_MODEL' and step.limit <= 200
        assert set(context) == {'posting', 'proof_points'}
        return {**SELECTION, 'reason': SELECTION['reason'] + '.  '}
    def schema(posting):
        form = fixture_schema(posting)
        form.fields.append(field('Cover letter', kind, file_upload=kind == 'file'))
        return form
    enqueue_prep(store, SCOPE, 1)
    card = execute_deck(store, store.claim(), reader=schema, call=call)
    assert calls == ['select_letter_proof']
    assert card['letter'] == ('Hello Example Studio,\n\nRegarding Engineer. What stands out to me is ' + SELECTION['reason'] +
        '.\n\nI built  12 reports: the {role} placeholder in the sample is literal.\n\nRegards,\nSample Applicant')
    assert card['letter_field_ids'] == ['Cover letter'] and card['proof_id'] == 'report' and not card['letter_needs_review']
    answer = card['answers']['Cover letter']
    assert answer['source'] == 'letter template' and answer['value'] == ('cover_letter' if kind == 'file' else card['letter'])
    edited = decide(store, SCOPE, 1, action='save', version=card['version'], letter='My reviewed version.')
    assert edited['letter'] == 'My reviewed version.'
    assert edited['answers']['Cover letter']['value'] == ('cover_letter' if kind == 'file' else edited['letter'])
    if kind != 'file':
        long_letter = 'A reviewed paragraph.\n\n' * 90
        accepted = decide(store, SCOPE, 1, action='accept', version=edited['version'], letter=long_letter)
        assert accepted['answers']['Cover letter']['value'] == long_letter.strip()
        assert 'cover_letter' not in accepted['files']


@pytest.mark.parametrize('bad', [
    {'reason': 'Sample word ' * 18}, {'reason': 'My previous role was similar.'},
    {'reason': 'The work fits me.'}, {'reason': "I'm a qualified engineer."},
    {'reason': 'The applicant built reporting software.'},
    {'reason': 'The team works together. Feedback is valuable.'},
    {'reason': 'Reviewing OPEN records, in the morning is worthwhile.'},
    {'reason': 'designing routes for 14 depots'}, {'reason': 'organizing books across twelve libraries'},
    {'reason': 'updating the neighborhood book exchange calendar for volunteers', 'proof_id': 'books'},
    {'proof_id': 'invented'}, {'reason': ''},
])
def test_invalid_selection_retries_once_then_flags_fallback(store, bad):
    path = store.app_path.parent / 'letter-template.md'
    path.write_text(TEMPLATE)
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET posting=json_set(posting,'$.description',?)",
                   ('The daily work includes reviewing open records in the morning.',))
    calls = []
    def call(step, context):
        calls.append(step.name)
        if len(calls) == 2:
            assert context['previous_response_error']
        return {**SELECTION, **bad}
    enqueue_prep(store, SCOPE, 1)
    card = execute_deck(store, store.claim(), reader=fixture_with_letter, call=call)
    assert calls == ['select_letter_proof'] * 2
    assert card['proof_id'] == 'first' and card['letter_needs_review']
    assert 'What stands out to me is the Engineer work described in the posting.\n' in card['letter']
    assert 'I made a demo calendar.' in card['letter']
    assert card['answers']['cover_letter']['needs_review'] and any('fallback' in f for f in card['flags'])


@pytest.mark.parametrize('reason', [
    'the chance to embed with client engineering teams and turn messy enterprise data into clear answers about AI value',
    'owning technical evaluations from first demo through security review for mid-market IT buyers',
    'the opportunity to help product teams turn complex usage data into clear recommendations that guide '
    'decisions about training and support for customers who need help getting started with unfamiliar software',
])
def test_template_recovers_on_retry_and_survives_question_writer_failure(store, reason):
    (store.app_path.parent / 'letter-template.md').write_text(TEMPLATE)
    def reader(posting):
        form = fixture_with_letter(posting)
        form.fields.append(field('Describe a project', 'textarea'))
        return form
    calls = []
    def call(step, context):
        calls.append(step.name)
        if step.name == 'select_letter_proof':
            if len(calls) == 1:
                return {**SELECTION, 'reason': 'word ' * 31}
            assert context['previous_response_error'] == (
                'The reason was 31 words. Shorten the employer-work noun phrase to at most 30 words.')
            return {**SELECTION, 'reason': reason}
        raise ValueError('Offline question writer unavailable')
    enqueue_prep(store, SCOPE, 1)
    card = execute_deck(store, store.claim(), reader=reader, call=call)
    assert calls == ['select_letter_proof', 'select_letter_proof', 'draft_apply_answers']
    assert card['proof_id'] == 'report' and not card['letter_needs_review']
    assert card['missing'] == [['Describe a project']] and f'What stands out to me is {reason}.' in card['letter']


@pytest.mark.parametrize('template', [True, False])
@pytest.mark.parametrize('has_question', [True, False])
def test_no_letter_field_skips_all_letter_work(store, template, has_question):
    if template:
        (store.app_path.parent / 'letter-template.md').write_text(TEMPLATE)
    def schema(posting):
        form = fixture_schema(posting)
        form.fields.extend([field('Cover letter', 'hidden'), field('Consent to share cover letter', 'text')])
        if has_question:
            form.fields.append(field('Why does this role interest you?', 'textarea'))
        return form
    fake = offline_services()[1]
    calls = []
    def call(step, context):
        calls.append(step.name)
        if step.name == 'check_apply_card':
            assert all(u['purpose'] == 'answer' for u in context['units'])
        return fake(step, context)
    enqueue_prep(store, SCOPE, 1)
    card = execute_deck(store, store.claim(), reader=schema, call=call)
    assert calls == (['draft_apply_answers', 'check_apply_card'] if has_question else [])
    assert not card['letter'] and not card['letter_field_ids'] and not card['flags'] and card['proof_id'] is None
    if has_question:
        assert card['answers']['Why does this role interest you?']['value']


def test_unplug_template_on_refresh_restores_generated_writer(store):
    path = store.app_path.parent / 'letter-template.md'
    path.write_text(TEMPLATE)
    fake = offline_services()[1]
    enqueue_prep(store, SCOPE, 1)
    first = execute_deck(store, store.claim(), reader=fixture_with_letter, call=fake)
    assert first['proof_id'] == 'first'
    path.unlink()
    enqueue_prep(store, SCOPE, 1, refresh=True)
    card = execute_deck(store, store.claim(), reader=fixture_with_letter, call=fake)
    assert card['proof_id'] is None and card['letter'].startswith('Dear Example Studio hiring team,')
    assert 'No letter template; using generated letter' in card['flags']


def test_malformed_template_is_reviewable_without_generated_substitute(store):
    (store.app_path.parent / 'letter-template.md').write_text(TEMPLATE + '- first: duplicate ID\n')
    enqueue_prep(store, SCOPE, 1)
    card = execute_deck(store, store.claim(), reader=fixture_with_letter, call=lambda *_: pytest.fail('Unexpected call'))
    assert card['letter_field_ids'] and card['letter_needs_review'] and card['letter'] == ''
    assert any('unique' in flag for flag in card['flags'])


def test_template_respects_personal_letter_instructions(store):
    (store.app_path.parent / 'letter-template.md').write_text(TEMPLATE)
    def reader(posting):
        form = fixture_with_letter(posting)
        form.fields[-1].description = 'Please do not use AI to draft your cover letter.'
        return form
    enqueue_prep(store, SCOPE, 1)
    card = execute_deck(store, store.claim(), reader=reader, call=lambda *_: pytest.fail('Unexpected selection'))
    assert card['letter_needs_review'] and not card['letter'] and card['proof_id'] is None


def test_private_standard_answers_and_current_location(store):
    root = store.app_path.parent
    example = Path(__file__).resolve().parents[1] / 'apply-profile.example.json'
    cfg = json.loads(example.read_text())
    cfg['standard_answers'].append(dict(match=['describe a project'], answer=None, flag=True, note='Pick a new project.'))
    (root / 'apply-profile.json').write_text(json.dumps(cfg))
    prefix_options = [dict(label='Yes, occasionally', value='available'), dict(label='No', value='declined')]
    startup = field('Have you worked at an early stage startup?', 'single_select',
                    options=[*prefix_options, dict(label='YES', value='exact')])
    startup.raw_type = 'radio'
    years = field('YEARS  of software engineering experience *', 'number')
    relocation = field('Are you OPEN TO RELOCATION?', 'single_select', options=prefix_options)
    ambiguous = field('Willing to relocate?', 'single_select',
                      options=[*prefix_options, dict(label='Yes, always', value='always')])
    travel = field('Willing to travel?', 'boolean', required=False)
    project = field('Describe a project', 'textarea')
    store.put(SCOPE, 'apply_answer', memory_key(project, 'Example Studio'),
              dict(answer='Old example.', question=project.label, finder_id=88, approved_at='2026-01-01'))
    consent = field('I consent to travel', 'boolean')
    survey = field('Travel', 'single_select', options=prefix_options, survey=True, required=False)
    city, location = field('What is your current city?'), field('What is your current location?')
    def schema(posting):
        return fixture_schema(posting).model_copy(update={
            'fields': [years, startup, relocation, ambiguous, travel, project, consent, survey, city, location]})
    enqueue_prep(store, SCOPE, 1)
    card = execute_deck(store, store.claim(), reader=schema, call=lambda *_: pytest.fail('Unexpected writing call'))
    a = card['answers']
    assert a[years.id]['value'] == '0' and a[startup.id]['value'] == 'exact'
    assert a[relocation.id]['value'] == 'available' and 'Sample Harbor' in a[relocation.id]['reason']
    assert a[ambiguous.id]['value'] is None and a[ambiguous.id]['needs_review']
    assert a[travel.id]['value'] is None and a[travel.id]['needs_review']
    assert a[travel.id]['reason'] == 'Needs your answer: Check the trip frequency and destinations.'
    assert a[project.id]['value'] is None and a[project.id]['source'] == 'standard answer'
    assert a[consent.id]['value'] is None and 'acknowledgement' in a[consent.id]['reason']
    assert a[survey.id]['value'] is None and not a[survey.id]['needs_review']
    assert a[city.id]['value'] == 'Example City' and a[location.id]['value'] == 'Example City, Oregon, United States'


def test_question_bank_counts_scoped_unanswered_labels_and_cli_order(store, monkeypatch, capsys):
    from career_agent.apply_deck import main
    choices = [dict(value='a', label='Weekdays'), dict(value='b', label='Weekends')]
    label = 'Preferred shift?'
    question = field(label, 'single_select', options=choices)
    memory = field('Favorite editor')
    store.put(SCOPE, 'apply_answer', memory_key(memory, 'Example Studio'),
              dict(answer='SampleEdit', question=memory.label, finder_id=8, approved_at='2026-09-01'))
    def schema(posting):
        fields = [question, field('First name', alternative_group='name'), field('Alternate name', alternative_group='name'),
                  memory, field('Hidden field', 'hidden'), field('Optional survey', survey=True, required=False)]
        if question.label == label:
            fields += [field('PREFERRED  SHIFT? *'), field('Lunch preference', required=False)]
        return fixture_schema(posting).model_copy(update={'fields': fields})
    enqueue_prep(store, SCOPE, 1)
    run = store.claim()
    execute_deck(store, run, reader=schema, call=lambda *_: pytest.fail('Unexpected call'))
    execute_deck(store, run, reader=schema, call=lambda *_: pytest.fail('Already prepared'))
    first = store.get(SCOPE, 'question_bank', 'preferred shift?')
    assert first['count'] == 1 and first['first_seen'] == first['last_seen']
    assert first['type'] == 'single_select' and first['options'] == ['Weekdays', 'Weekends']
    with store.db() as db:
        db.execute("""INSERT INTO finder_jobs(scope,run_id,canonical_url,company_key,route,posting,created_at,status)
            SELECT scope,run_id,canonical_url||'2','second',route,json_set(posting,'$.company','Second Example Studio',
                '$.url',canonical_url||'2'),created_at,'saved' FROM finder_jobs WHERE id=1""")
    question.label = 'Preferred  SHIFT?'
    enqueue_prep(store, SCOPE, 2)
    execute_deck(store, store.claim(), reader=schema, call=lambda *_: pytest.fail('Unexpected call'))
    store.put('different-candidate', 'question_bank', 'private', dict(label='Private example', count=99))
    monkeypatch.setenv('CAREER_DATA_DIR', str(store.app_path.parent.parent))
    monkeypatch.setattr('sys.argv', ['deck', 'questions', '--offline'])
    main()
    shift, lunch = json.loads(capsys.readouterr().out)
    assert shift['id'] == first['id'] and shift['label'] == question.label and shift['count'] == 2
    assert shift['first_seen'] == first['first_seen'] and shift['last_seen'] >= first['last_seen']
    assert shift['employer'] == 'Second Example Studio' and shift['finder_id'] == 2
    assert lunch['id'] == 'lunch preference' and lunch['count'] == 1


def test_salary_estimate_when_posting_has_no_range(store):
    from career_agent.deck_answers import ApplyProfile, draft_answers
    form = ApplicationForm(ats='greenhouse', board='test', job_id='1', title='PM', apply_url='', source_url='',
                           fields=[field('Desired salary'), field('Desired salary number', 'number')])
    cfg = ApplyProfile(salary_policy='posting_range', salary_floor=70000,
                       salary_estimate_low=85000, salary_estimate_high=95000)
    answers, _ = draft_answers(store, SCOPE, form, dict(company='Example Studio', location='Chicago, IL'),
                               {}, {}, cfg)
    assert answers['Desired salary'].value == '$85,000–$95,000'
    assert answers['Desired salary'].needs_review and 'Estimated' in answers['Desired salary'].reason
    assert answers['Desired salary number'].value == '90000'
    assert answers['Desired salary number'].needs_review


def test_posting_salary_accepts_trailing_currency():
    from career_agent.deck_answers import posting_salary
    text = 'The salary range in United States of America for this position is 111,000.00 to 139,000.00 USD Annual.'
    assert '111,000.00 to 139,000.00 USD' in posting_salary({'description': text})


def test_acknowledgements_are_filled_only_when_authorized(store):
    from career_agent.ats_consent import accept_authorized_acknowledgement
    from career_agent.ats_schema import ApplicationForm, Option
    from career_agent.deck_answers import ApplyProfile, draft_answers
    certify = FormField(id='cert', name='cert', label='I have read and agree to the terms listed above.',
                        type='boolean', required=True, raw_type='checkbox')
    terms = FormField(id='terms', name='terms', label='I consent to the above terms and conditions.',
                      type='boolean', required=True, raw_type='checkbox')
    form = ApplicationForm(ats='greenhouse', board='test', job_id='1', title='Role', apply_url='', source_url='',
                           fields=[certify, terms])
    job = dict(company='Example Studio')
    cfg = ApplyProfile()
    pending, _ = draft_answers(store, SCOPE, form, job, {}, {}, cfg, authorized=False)
    assert pending['cert'].value is None and pending['terms'].value is None
    accepted, _ = draft_answers(store, SCOPE, form, job, {}, {}, cfg, authorized=True)
    assert accepted['cert'].value == accepted['terms'].value == 'Yes'
    assert accepted['cert'].source == accepted['terms'].source == 'accept authorization'
    assert accept_authorized_acknowledgement(certify) == 'certification'
    assert accept_authorized_acknowledgement(terms) == 'data_processing'


def test_required_hispanic_draft_uses_private_eeo_only_without_decline(store):
    from career_agent.ats_schema import ApplicationForm, Option
    from career_agent.deck_answers import ApplyProfile, draft_answers
    def hispanic(**kw):
        props = dict(id='h', name='hispanicOrLatino', label='Hispanic or Latino', type='single_select',
                     required=True, raw_type='select', survey=True,
                     options=[Option(label='Yes', value='Yes'), Option(label='No', value='No')])
        props.update(kw)
        return FormField(**props)
    form = ApplicationForm(ats='greenhouse', board='test', job_id='1', title='Role', apply_url='', source_url='',
                           fields=[hispanic()])
    cfg = ApplyProfile()
    profile = {'eeo': {'hispanic_or_latino': 'Yes'}}
    job = dict(company='Example Studio')
    answers, _ = draft_answers(store, SCOPE, form, job, profile, {}, cfg)
    assert answers['h'].value == 'Yes'
    with_decline = hispanic()
    with_decline.options.append(Option(label='I do not wish to answer', value='decline'))
    form = form.model_copy(update={'fields': [with_decline]})
    answers, _ = draft_answers(store, SCOPE, form, job, profile, {}, cfg)
    assert answers['h'].value == 'decline'
    optional = hispanic(required=False)
    form = form.model_copy(update={'fields': [optional]})
    answers, _ = draft_answers(store, SCOPE, form, job, profile, {}, cfg)
    assert answers['h'].value is None


def test_load_profile_keeps_only_private_hispanic_eeo(store):
    root = store.app_path.parent
    (root / 'apply-profile.json').write_text(json.dumps(dict(
        first_name='Example', eeo={'hispanic_or_latino': 'Yes', 'gender': 'Female', 'ethnicity': 'Hispanic'})))
    profile, _, _ = load_profile(store, SCOPE)
    assert profile['eeo'] == {'hispanic_or_latino': 'Yes'}
    (root / 'apply-profile.json').write_text(json.dumps(dict(first_name='Example')))
    profile, _, _ = load_profile(store, SCOPE)
    assert profile['eeo'] == {}


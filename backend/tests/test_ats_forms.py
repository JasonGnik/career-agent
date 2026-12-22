"""Score every captured control, including options, visibility, surveys and alternative inputs."""
import json
from pathlib import Path

import httpx
import pytest

from career_agent.application_browser import application_url
from career_agent.applications import ApplicationProfile
from career_agent.ats_drafting import draft_form
from career_agent.ats_forms import ASHBY_QUERY, normalize_form, read_form
from career_agent.ats_schema import coverage, parse_posting

ROOT = Path(__file__).parent / 'fixtures' / 'ats'
CASES = sorted(f for ats in ('greenhouse','lever','ashby') for f in (ROOT / ats).glob('*.json'))
# A partial candidate profile deliberately leaves consent, surveys and missing facts blank.
REQUIRED_ANSWERS = {'Ashby':(3,7), 'notion':(6,8), 'openai':(6,11), 'airbnb':(6,17),
                    'reddit':(7,12), 'stripe':(6,15), 'leverdemo':(4,4), 'palantir':(4,13), 'spotify':(6,9)}
PROFILE = ApplicationProfile(first_name='Robin', last_name='River', email='robin@example.test',
    phone='5550100', location='Chicago', country='United States', github_url='https://github.com/example',
    portfolio_url='https://example.test/work', linkedin_url='https://www.linkedin.com/in/example',
    website='https://example.test', current_company='Example Studio', start_date='2027-01-04',
    willing_to_relocate=False, work_authorization={'US':True}, visa_sponsorship={'US':False}).model_dump()


def load_form(path):
    raw = json.loads(path.read_text(encoding='utf-8'))
    meta = raw['meta']
    posting = parse_posting(meta.get('apply_url') or meta['absolute_url'], board=meta['board'])
    form = normalize_form(posting, raw.get('payload', raw.get('posting')),
                          raw.get('apply_form_html', raw.get('apply_form_fields')))
    return raw, posting, form


def expected(raw):
    meta = raw['meta']
    rows = {}
    def row(key, name, label, kind, required, opts):
        assert key not in rows
        rows[key] = [name, label, kind, required, opts, kind == 'file']
    if meta['ats'] == 'greenhouse':
        job = raw['payload']
        questions = job['questions'] + job['location_questions'] + [
            q for section in job['compliance'] or [] for q in section['questions']]
        for q in questions:
            for c in q['fields']:
                key = c['name']
                kind = {'input_text': key if key in ('email','phone','location') else 'text', 'textarea':'textarea',
                        'input_file':'file','input_hidden':'hidden','multi_value_single_select':'single_select',
                        'multi_value_multi_select':'multi_select'}[c['type']]
                row(key, key, q['label'].strip(), kind, q['required'], [[str(o['value']),o['label']] for o in c.get('values',[])])
    elif meta['ats'] == 'ashby':
        job = raw['payload']
        for form in [job['applicationForm'], *job['surveyForms']]:
            for section in form['sections']:
                for e in section['fieldEntries']:
                    f = e['field']
                    key = f['path'] or e['id']
                    kind = {'String':'text','Email':'email','Phone':'phone','File':'file','Location':'location',
                            'Date':'date','Boolean':'boolean','LongText':'textarea','ValueSelect':'single_select',
                            'MultiValueSelect':'multi_select'}[f['type']]
                    row(key,key,f['title'],kind,e['isRequired'],[[o['value'],o['label']] for o in f.get('selectableValues',[])])
    elif 'apply_form_fields' in raw:
        for c in raw['apply_form_fields']:
            key = c['name']
            kind = {'file':'file','email':'email','radio':'single_select','select':'single_select','checkbox':'multi_select',
                    'textarea':'textarea','text':key if key in ('phone','location') else 'url' if key.startswith('urls[') else 'text'}[c['type']]
            row(key,key,c['label'],kind,c['required'],[])
    else:
        return json.loads((ROOT / 'expected' / (meta['board'] + '.json')).read_text())
    return rows


def scores(form, reference, answered):
    actual = {f.id: [f.name,f.label,f.type,f.required,[[o.value,o.label] for o in f.options],f.file_upload]
              for f in form.fields}
    count = sum(reference.get(k) == v for k,v in actual.items())
    return {'parse_correctness': count / len(actual.keys() | reference.keys()), **coverage(form.fields, answered)}


@pytest.mark.parametrize('path', CASES, ids=lambda f:f.stem)
def test_complete_captured_form(path):
    raw, posting, form = load_form(path)
    assert (form.title, form.board, form.job_id) == (raw['meta']['title'], raw['meta']['board'], str(raw['meta']['job_id']))
    assert form.source_url == (raw['meta'].get('source_url') or raw['meta']['posting_url'])
    assert form.apply_url == posting.apply_url
    reference = expected(raw)
    draft = draft_form(form, PROFILE, {'resume':'tailored.pdf'})
    answered = {key for key,a in draft.answers.items() if a.value is not None}
    result = scores(form, reference, answered)
    assert result['parse_correctness'] == 1.0
    assert result['field_coverage'] == draft.field_coverage
    assert (draft.answered_required, draft.required_fields) == REQUIRED_ANSWERS[form.board]
    for f in form.fields:
        a = draft.answers[f.id]
        if f.survey or f.type == 'hidden':
            assert a.value is None
        if a.value is None and f.type != 'hidden':
            assert a.needs_review and a.reason
        elif a.value is not None:
            allowed = {*[v for v in PROFILE.values() if isinstance(v,str)], 'Robin River','Yes','No','resume'}
            if f.options:
                allowed = {o.value for o in f.options if o.label in allowed}
            assert set(a.value if isinstance(a.value,list) else [a.value]) <= allowed


@pytest.mark.parametrize('path', [f for f in CASES if 'palantir' not in f.name], ids=lambda f:f.stem)
def test_reader_sends_only_verified_public_requests(path):
    raw, posting, expected_form = load_form(path)
    seen = []
    def serve(r):
        seen.append((r.method,str(r.url)))
        assert 'authorization' not in r.headers
        if posting.ats == 'ashby':
            assert r.headers['origin'] == 'https://jobs.ashbyhq.com'
            assert json.loads(r.content) == {'query':ASHBY_QUERY,'operationName':'ApiJobPosting','variables':{
                'organizationHostedJobsPageName':posting.board,'jobPostingId':posting.job_id}}
            return httpx.Response(200,json={'data':{'jobPosting':raw['payload']}})
        if str(r.url) == posting.apply_url:
            return httpx.Response(200,text=raw['apply_form_html'])
        return httpx.Response(200,json=raw.get('payload',raw.get('posting')))
    assert read_form(posting, transport=httpx.MockTransport(serve)) == expected_form
    assert seen == [('POST' if posting.ats == 'ashby' else 'GET',posting.source_url)] + (
        [('GET',posting.apply_url)] if posting.ats == 'lever' else [])


@pytest.mark.parametrize('host', ['boards.greenhouse.io','boards.eu.greenhouse.io','job-boards.greenhouse.io','job-boards.eu.greenhouse.io'])
def test_greenhouse_posting_and_company_identity(host):
    p = parse_posting(f'https://{host}/stripe/jobs/8172510?src=abc')
    assert p.source_url == 'https://boards-api.greenhouse.io/v1/boards/stripe/jobs/8172510?questions=true'
    hosted = 'job-boards.eu.greenhouse.io' if '.eu.' in host else 'job-boards.greenhouse.io'
    assert p.apply_url == f'https://{hosted}/stripe/jobs/8172510'
    company = 'https://example.test/jobs?gh_jid=8172510'
    assert parse_posting(company) is None
    assert parse_posting(company, saved_id='greenhouse:stripe:8172510').board == 'stripe'
    with pytest.raises(ValueError):
        parse_posting(company, saved_id='greenhouse:other:1')


def test_lever_eu_and_ashby_application_urls():
    lever = parse_posting('https://jobs.eu.lever.co/demo/abc')
    assert lever.source_url == 'https://api.eu.lever.co/v0/postings/demo/abc'
    assert application_url(lever.apply_url) == 'https://jobs.eu.lever.co/demo/abc/apply'
    base = 'https://jobs.ashbyhq.com/notion/1fc309c8-da20-4ff2-84c7-8b863ece2b0a'
    assert parse_posting(base) == parse_posting(base+'/application')
    for url in [base,base+'/application']:
        assert application_url(url+'?utm_source=test') == base+'/application'
    for url in [base.replace('https:', 'http:'), base.replace('.com', '.com.evil'), base+'/foo',
                base.replace('.com', '.com:456'), base.replace('jobs.', 'user@jobs.'),base+'/../application']:
        with pytest.raises(ValueError):
            application_url(url)
        assert parse_posting(url) is None


def test_draft_keeps_legal_scope_consent_and_motivation_distinct():
    raw, _, form = load_form(next(f for f in CASES if 'airbnb' in f.name))
    q = 'Why have you chosen to apply to Airbnb?'
    def assess(questions):
        assert questions == [q]
        return [dict(question=q, answer='I would like to apply my event planning experience.',
                     explanation='Based on the supplied resume.', citation_check=True, status='supported',
                     evidence=[{'source_id':'resume:test','quote':'Planned events.'}])]
    a = draft_form(form, PROFILE, {'resume':'resume.pdf'}, assess=assess).answers
    assert a['question_70581080'].needs_review and a['question_70581080'].source == 'model_judgment'
    assert a['question_70581080'].evidence
    for field in ['question_70581082','question_70581081[]','question_70581086','question_70581083','question_70581084']:
        assert a[field].value is None
    _, _, ashby = load_form(next(f for f in CASES if 'openai' in f.name))
    answers = draft_form(ashby, PROFILE, {}, job={'country':'United States'}).answers
    auth = next(f for f in ashby.fields if f.label.startswith('Are you authorized'))
    assert answers[auth.id].value == 'Yes'
    assert draft_form(ashby, PROFILE, {}, job={'country':'France'}).answers[auth.id].value is None


def test_lever_rejects_cross_tenant_or_redirect_before_reading_html():
    _, posting, _ = load_form(next(f for f in CASES if 'spotify' in f.name))
    for response in [httpx.Response(200,json={'id':posting.job_id,'applyUrl':posting.apply_url.replace('/spotify/','/other/')}),
                     httpx.Response(302,headers={'location':'https://example.test'})]:
        calls = []
        def serve(r):
            calls.append(r)
            return response
        with pytest.raises((ValueError,httpx.HTTPStatusError)):
            read_form(posting, transport=httpx.MockTransport(serve))
        assert len(calls) == 1


def test_demographic_options_and_future_types_remain_inspectable():
    from career_agent.ats_forms import greenhouse_fields, ashby_fields
    fields = greenhouse_fields({'demographic_questions': {'questions': [
        {'id':17, 'label':'Optional identity', 'type':'multi_value_multi_select', 'required':None,
         'answer_options':[{'id':12, 'label':'Self-describe', 'free_form':True}]}]}})
    assert not fields[0].required
    assert len(fields) == 1 and fields[0].survey and fields[0].options[0].value == '12'
    entry = {'id':'entry-id','field':{'type':'FutureWidget','title':'Future question'},'isRequired':True}
    payload = {'applicationForm': {'sections':[{'fieldEntries':[entry]}]}}
    new = ashby_fields(payload)[0]
    assert (new.id, new.type, new.raw_type, new.required) == ('entry-id','unsupported','FutureWidget', True)


def test_lever_label_scope_and_required_marker_are_local_to_each_question():
    from career_agent.ats_lever import parse_lever_html
    fields = parse_lever_html("""<p>Job description <input name="unrelated"></p>
        <form id="application-form"><label for="u">Homepage</label><input id="u" name="website" type="url">
        <div class="application-question"><div class="application-label">Travel<span class="required">✱</span></div>
        <label><input type="radio" name="travel" value="1">Yes</label>
        <label><input type="radio" name="travel" value="0">No</label></div></form>""")
    assert [(f.id,f.label,f.required) for f in fields] == [('website','Homepage',False),('travel','Travel',True)]
    assert [(o.value,o.label) for o in fields[1].options] == [('1','Yes'),('0','No')]


def test_survey_requires_explicit_job_scoped_answer_and_model_cannot_fill_it():
    _, _, form = load_form(next(f for f in CASES if 'notion-' in f.name))
    key = '_systemfield_eeoc_gender'
    fact = {key:'Decline to self-identify'}
    assert draft_form(form,{**PROFILE,'answers':fact},{}).answers[key].value is None
    explicit = draft_form(form,PROFILE,{},job_answers=fact).answers[key]
    assert explicit.value == 'decline_to_self_identify' and explicit.needs_review
    assert explicit.source == 'job_answer'


def test_required_coverage_counts_greenhouse_alternatives_once():
    _, _, form = load_form(next(f for f in CASES if 'airbnb' in f.name))
    answers = {f.id for f in form.fields} - {'resume', 'resume_text'}
    incomplete = coverage(form.fields, answers)
    assert incomplete == {'required_fields':17,'answered_required':16,'field_coverage':16/17}
    for alternative in ['resume','resume_text']:
        assert coverage(form.fields,answers | {alternative})['field_coverage'] == 1


def test_unsupported_model_metric_stays_blank():
    _, _, form = load_form(next(f for f in CASES if 'airbnb' in f.name))
    def assess(qs):
        return [dict(question=q,status='supported',citation_check=True,answer='I managed 35 launches.',
                     explanation='Past work.',evidence=[{'source_id':'resume','quote':'Helped with launches.'}]) for q in qs]
    draft = draft_form(form, PROFILE, {}, assess=assess)
    assert draft.answers['question_70581080'].value is None
    assert draft.answers['question_70581080'].needs_review

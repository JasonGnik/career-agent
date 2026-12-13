import pytest

from career_agent.ats_schema import FormField
from career_agent.question_families import classify
from career_agent.semantic_index import _rank, neighbors


def key(label, kind):
    field = FormField(id='q', name='q', label=label, type=kind, raw_type=kind, required=True)
    return classify(field, {'company': 'Green Machines'}, country='Canada')


def test_local_encoder_normalizes_and_caches():
    _rank.cache_clear()
    ranked = neighbors('Home municipality?')
    assert ranked[0][0] == 'identity.city'
    assert ranked is neighbors(' home   MUNICIPALITY ')
    assert _rank.cache_info().hits == 1
    _rank.cache_clear()
    assert ranked == neighbors('Home municipality?')
    assert not neighbors('word ' * 130)


@pytest.mark.parametrize('original,other,unsafe,kind', [
    ('Current employer', 'Who do you work for today?', 'Current employer phone', 'text'),
    ('Current city', 'Municipality where you reside', 'City where you grew up', 'text'),
    ('Legal name', 'Name on your government identification', 'Name of your legal counsel', 'text'),
    ('Current title', 'Your present job designation', 'Current job title of your manager', 'text'),
    ('Given name', 'Forename shown on your identification', 'First name of your colleague', 'text'),
    ('Have you used Rust?', 'Any hands-on background with Rust?', 'Have you used Rust in production?', 'boolean'),
    ('Have you used C?', 'Is C a tool you have used?', 'Is C++ a tool you have used?', 'boolean'),
    ('Have you used Python?', 'Have you put Python to use?', 'Have you taught Python?', 'boolean'),
    ('How many years of professional experience with SQL?', 'Time spent using SQL on the job, in years',
     'How many years of experience with SQL?', 'number'),
    ('Do you hold a security clearance?', 'Is your security clearance still valid?',
     'Have you ever been granted security clearance?', 'boolean'),
])
def test_equivalent_and_nearby_assertions(original, other, unsafe, kind):
    saved = key(original, kind)
    assert saved.reusable
    assert key(other, kind).question_key == saved.question_key
    assert key(unsafe, kind).question_key != saved.question_key


@pytest.mark.parametrize('label', [
    'Does your experience include using Kubernetes?',
    'Is Kubernetes something you have used before?',
    'Have you ever had occasion to work with Kubernetes?',
])
def test_named_tool_is_not_confused_with_surrounding_request(label):
    spec = key(label, 'boolean')
    assert spec.question_key == key('Have you used Kubernetes?', 'boolean').question_key
    assert spec.slots == {'skill': 'kubernetes'}


def test_phone_country_is_never_residence_on_refresh():
    from career_agent.ats_schema import ApplicationForm
    from career_agent.deck_answers import ApplyProfile, refresh_profile_answers

    phone = FormField(id='phone', name='phone', raw_type='phone_country', type='single_select',
                      label='Phone country', required=True)
    job = {'company': 'Example', 'country': 'Canada'}
    assert not classify(phone, job).reusable
    form = ApplicationForm(ats='greenhouse', board='example', job_id='1', title='Analyst',
                           apply_url='https://example.org/apply', source_url='', fields=[phone])
    answers = {'phone': {'source': 'answer memory', 'value': 'Canada'}}
    profile = {'country': 'Canada', 'phone_country': 'United States'}
    refresh_profile_answers(form, job, answers, lambda: (profile, ApplyProfile(), {}))
    assert answers['phone']['value'] == 'United States'


def test_project_context_is_retained_when_grouping_skill_questions():
    job = key('Have you used Rust in projects?', 'boolean')
    assert job.reusable
    assert key('Have you used Rust on a project?', 'boolean').question_key == job.question_key
    assert key('Have you used Rust?', 'boolean').question_key != job.question_key
    assert key('Have you used Rust in production projects?', 'boolean').question_key != job.question_key


@pytest.mark.parametrize('product', ['AWS Lambda', 'Google Cloud', 'Acme Analytics', 'C++'])
def test_product_span_preserves_qualifications(product):
    def identifier(label):
        return key(label.format(product), 'boolean').question_key

    general = identifier('Have you used {}?')
    assert identifier('Have you used {} in practice?') == general
    assert identifier('Have you had hands-on exposure to {}?') == general
    assert identifier('Does your technical background include working with {}?') == general
    assert identifier('Have you used {} in production?') != general
    assert identifier('Have you used {} on a project?') != general
    assert identifier('Have you used {} or Excel?') != general
    assert identifier('Have you used {} professionally?') != general
    if ' ' in product:
        assert key('Have you used ' + product.split()[0] + '?', 'boolean').question_key != general


@pytest.mark.parametrize('country', ['Canada', 'United States', 'United Kingdom'])
def test_legal_work_is_never_a_skill_object(country):
    for phrase in ['legally authorized to work', 'authorized to work lawfully']:
        field = FormField(id='q', name='q', label=f'Are you {phrase} in {country}?',
                          type='boolean', raw_type='boolean', required=True)
        assert classify(field, {}, country=country).family == 'eligibility.work_authorized'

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

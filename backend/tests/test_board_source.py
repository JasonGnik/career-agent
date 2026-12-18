import pytest

from career_agent.ats_schema import FormField
from career_agent.deck_answers import resolve_screening_answer


@pytest.mark.parametrize('kind, expected', [('text', 'Freehire'), ('single_select', 'o'), ('multi_select', ['o'])])
def test_discovery_uses_original_board(kind, expected):
    field = FormField(id='channel', name='channel', label='Where did you first hear about Example?',
                      type=kind, raw_type=kind, required=True,
                      options=[] if kind == 'text' else [dict(label='Other', value='o'), dict(label='Indeed', value='i')])
    job = dict(company='Example Group', url='https://freehire.me/jobs/example-opening')
    assert resolve_screening_answer(field, job, {}, ats='ashby').value == expected
    job['url'] = 'https://indeed.com/viewjob?jk=123'
    assert resolve_screening_answer(field, job, {}, ats='ashby').value == (
        'Indeed' if kind == 'text' else ['i'] if kind == 'multi_select' else 'i')
    for url in ['https://indeed.com.example.org/jobs/1', 'https://jobs.lever.co/example/1']:
        job['url'] = url
        assert resolve_screening_answer(field, job, {}, ats='lever') is None
    job['url'] = 'https://indeed.com/viewjob?jk=123'
    field.label = 'How did you hear about us and who referred you?'
    assert resolve_screening_answer(field, job, {}, ats='ashby') is None

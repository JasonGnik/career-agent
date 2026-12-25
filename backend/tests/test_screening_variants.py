from datetime import date

import pytest

from career_agent.answer_rules import rule_answer
from career_agent.ats_schema import FormField
from career_agent.deck_answers import ApplyProfile

US = 'United States'
INTERVIEW = {'work_authorization.status': 'us_citizen'}


def propose(question, options=(), *, country=US, interview=None, rows=(), profile=None, **context):
    kind = 'single_select' if options else 'boolean'
    field = FormField(id='q', name='q', label=question, type=kind, required=True, raw_type=kind,
                      options=[dict(value=f'opt{i}', label=label) for i, label in enumerate(options)], **context)
    return rule_answer(field, profile or {}, dict(company='Example', title='Analyst', location=country),
                       rows, date(2026, 1, 1), cfg=ApplyProfile(), country=country, interview=interview)


@pytest.mark.parametrize('question, label', [
    ('Are you authorized to work in the United States without sponsorship in the future?', 'Yes'),
    ('Will you now, or sometime in the future, require visa sponsorship?', 'No'),
    ('I am authorized to work in the US.', 'Yes'),
    ('What type of visa will you require? (if applicable to above)', 'Not applicable'),
    ('Select which best describes your right to work in the US?', 'I have permanent work rights'),
    ('Which option best describes your current and future work authorization status in the United States?',
     'US Citizen or Permanent Resident (Green Card)'),
])
def test_confirmed_us_status_resolves_only_matching_choice(question, label):
    choices = ['Other', label]
    assert propose(question, choices, interview=INTERVIEW).value == 'opt1'
    assert propose(question, choices[::-1], interview=INTERVIEW).value == 'opt0'
    assert not propose(question, choices + [label], interview=INTERVIEW)
    assert not propose(question, choices)
    assert not propose(question, choices, interview=INTERVIEW, country='Canada')
    assert not propose(question, choices, interview=INTERVIEW, description='Do you also hold a clearance?')
    assert not propose(question, choices, interview=INTERVIEW, profile={'visa_sponsorship': {US: True}})


def test_work_status_never_implies_other_eligibility():
    assert not propose('Are you authorized to work in the US and Canada?', interview=INTERVIEW)
    assert not propose('I am authorized to work in the US and hold a security clearance.', interview=INTERVIEW)

from datetime import date

from career_agent.answer_rules import rule_answer
from career_agent.deck_answers import answer_key, resolve_screening_answer
from test_deck_sensitive_review import field

US = 'United States'
STATUS = {'work_authorization.status': 'us_citizen'}
PROFILE = dict(country=US, work_authorization={US: True}, visa_sponsorship={US: False})
JOB = dict(company='Example', location='New York, NY; Canada; United States', description='Pay (NYC location)')
OPTIONS = [dict(label='Yes', value='y'), dict(label='No', value='n')]


def test_conditional_location_requires_matching_fact_and_instruction():
    label = ('If applying for New York: will you require visa sponsorship either now or in the future '
             'in order to work in the US? (Applying for Brussels? Select No.)')
    f = field(label, 'single_select', options=OPTIONS)
    answer = rule_answer(f, PROFILE, JOB, [], date.today(), interview=STATUS)
    assert answer.value == 'n' and answer.needs_review
    assert not rule_answer(f, {}, JOB, [], date.today(), interview=STATUS)
    other = f.model_copy(update={'label': label.replace('Select No', 'Select Yes')})
    assert not rule_answer(other, PROFILE, JOB, [], date.today(), interview=STATUS)


def test_maintenance_only_proposes_for_a_supported_us_location():
    label = 'Will you now, or in the future, require visa sponsorship to maintain work eligibility?'
    f = field(label, 'single_select', options=OPTIONS, description='Select...')
    answer = rule_answer(f, PROFILE, JOB, [], date.today(), interview=STATUS)
    assert answer.value == 'n' and answer.needs_review
    assert not rule_answer(f, PROFILE, JOB, [], date.today(), country='Canada', interview=STATUS)
    assert not rule_answer(f, PROFILE, dict(JOB, location='Distributed'), [], date.today(), interview=STATUS)
    assert not rule_answer(f, PROFILE, JOB, [], date.today(), interview={})


def test_binary_authorization_memory_leaves_room_for_more_specific_profile_evidence():
    f = field('Are you legally authorized to work in the United States?', 'single_select', options=[
        dict(value='one', label='I am authorized to work in the United States for my present employer only'),
        dict(value='any', label='I am authorized to work in the United States for any employer')])
    key = answer_key('work_authorization:United States')
    saved = resolve_screening_answer(f, JOB, {key: dict(answer='Yes')}, ats='greenhouse', country=US, profile=PROFILE)
    assert not saved.source and not saved.value
    assert rule_answer(f, PROFILE, JOB, [], date.today(), interview=STATUS, country=US).value == 'any'
    conflict = resolve_screening_answer(f, JOB, {key: dict(answer='No')}, ats='greenhouse', country=US, profile=PROFILE)
    assert conflict.source == 'answer memory' and not conflict.value

from datetime import date

from career_agent.answer_rules import category, rule_answer
from career_agent.ats_schema import FormField
from career_agent.deck_answers import ApplyProfile, workplace_answer
from career_agent.deck_screening import residence_answer


def field(label, kind='boolean'):
    return FormField(id='work', name='work', label=label, required=True, type=kind, raw_type=kind)


def test_commitment_is_not_residence():
    profile = {'city': 'Portland', 'state': 'OR', 'country': 'United States',
               'answer_preferences': {'willing_any_location': True}}
    question = field('Are you based in NYC / willing to relocate to NYC?')
    assert rule_answer(question, profile, {}, [], date.today()).value == 'Yes'
    assert not workplace_answer(question, question.label.lower(), {}, profile, ApplyProfile())
    local = field('Are you local to our region and willing to work five days in our office?')
    assert not rule_answer(local, profile, {}, [], date.today())
    draft = rule_answer(local.model_copy(update={'type': 'text'}), profile, {}, [], date.today())
    assert 'Portland' in draft.value and 'relocate' in draft.value and draft.needs_review


def test_schedule_essay_does_not_take_a_binary_answer():
    question = field('We work on weekends. How would you structure your week for the best results?', 'textarea')
    assert category(question) == 'narrative'
    assert not rule_answer(question, {}, {}, [], date.today())


def test_time_zone_menu_requires_unambiguous_state():
    question = field('Time zone', 'single_select')
    question = FormField.model_validate({**question.model_dump(), 'options': [
        dict(label='EST (Eastern Standard Time)', value='e'),
        dict(label='CST (Central Standard Time)', value='c')]})
    assert residence_answer(question, 'time zone', dict(state='WI', country='US'), {}, {}).value == 'c'
    assert not residence_answer(question, 'time zone', dict(state='FL', country='US'), {}, {})

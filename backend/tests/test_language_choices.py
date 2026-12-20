from test_answer_rules import answer, control

from career_agent.answer_rules import reusable_edit


def test_languages_match_coded_options_without_assuming_fluency():
    options = ['Dutch (NLD)', 'French (FRA)', 'Spanish (SPA)']
    skills = control('Language Skill(s) (Check all that apply)', options, kind='multi_select')
    saved = {'languages': 'French (native), Spanish: conversational'}
    assert answer(skills, saved).value == ['opt1', 'opt2']
    assert not answer(skills, {'languages': 'French, German'})
    assert not reusable_edit(skills, ['opt1'], {})
    fluent = control('Which languages are you fluent in?', options, kind='multi_select')
    assert not answer(fluent, saved)
    assert answer(fluent, {'languages': 'French (native)'}).value == ['opt1']


def test_a_general_gpa_cannot_be_reused_across_different_degrees():
    field = control('GPA (Graduate)')
    assert not answer(field, {'gpa': '3.9'})
    assert not reusable_edit(field, '3.9', {})

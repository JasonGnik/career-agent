from datetime import date
from types import SimpleNamespace

from test_answer_rules import answer, control

from career_agent.answer_rules import rule_answer
from career_agent.ats_drafting import Answer
from career_agent.deck_answers import resolve_follow_ups


def test_conditional_choice_tracks_adjacent_answer_across_edits():
    parent = control('Have you worked here?', ['Yes', 'No'])
    field = control("If yes, choose the division. If no, select 'N/A'.", ['Production', 'N/A'])
    parent.id = 'parent'
    form = SimpleNamespace(fields=[parent, field])
    assert not answer(field)
    answers = {field.id: Answer().model_dump()}
    for choice, expected in [(None, None), ('opt1', 'opt1'), ('opt0', None)]:
        answers[parent.id] = Answer(value=choice, source='job_answer', needs_review=False).model_dump()
        resolve_follow_ups(form, answers)
        assert answers[field.id]['value'] == expected


def test_relocation_instruction_is_never_an_unconditional_attention_check():
    field = control('Work address? If you would need to relocate, please type "relocating".')
    profile = dict(city='Nashville', answer_preferences={'willing_any_location': True, 'draft_unverified': True})
    assert not rule_answer(field, profile, dict(location='Nashville'), [], date.today())
    assert not rule_answer(field, profile, dict(location='Remote'), [], date.today())
    move = rule_answer(field, profile, dict(location='Denver'), [], date.today())
    assert move.needs_review and move.value == 'relocating'

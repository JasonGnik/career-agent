import pytest

from career_agent.answer_fill import factual
from career_agent.apply_deck import draft_questions
from career_agent.ats_drafting import Answer
from career_agent.ats_schema import FormField
from career_agent.deck_answers import model_question

JOB = dict(company='Pine', title='Engineer', description='Improve customer support tools.')


def prompt(label, *, required=True, description=''):
    return FormField(id='q', name='q', label=label, type='textarea', raw_type='textarea',
                     required=required, description=description)


@pytest.mark.parametrize('label', [
    'What exceptional work have you done?',
    'How have you used automation to improve your work?',
    'Send a brief note about a time you made a customer successful.',
    "What's the hardest thing you've done?",
    'Walk us through a project you built.',
    'Please share a few sentences about your experience in robotics.',
    'What makes you a strong candidate for this role?',
    'A customer reports a lost order. What do you do?',
    "Which product would you change? How would you know it worked?",
    'What makes you excited about robotics?',
    'In your own words, why Pine?',
    'Why would you be a good fit for our team?',
    'Why should we hire you?',
    'What makes you stand out as a candidate?',
    'What has been your favourite project?',
    'What is your proudest accomplishment and why?',
    'What are the most interesting aspects of this role?',
    'How do you use automation in day-to-day work?',
    "What's the most hands-on problem you've worked on?",
    'Which project have you led that matters the most to you?',
])
@pytest.mark.parametrize('kind', ['text', 'textarea'])
def test_essay_is_routed_to_writer_only(label, kind):
    field = prompt(label).model_copy(update={'type': kind})
    assert model_question(field, JOB, {})
    assert not factual(field, JOB)


@pytest.mark.parametrize('label', [
    'Anything else?', 'Anything else you would like to share?', 'Additional information (optional)',
    'Is there anything else we should know about you?', 'Message to the hiring team',
    'Is there anything else you want to add, such as why you are a good fit?',
])
def test_optional_catch_all_waits_for_the_candidate(label):
    field = prompt(label, required=False)
    assert not model_question(field, JOB, {})
    assert not factual(field, JOB)
    assert model_question(field, JOB, {}, from_notes=True)


@pytest.mark.parametrize('label', [
    'Share a link to your favorite project.', 'Your proudest project URL',
    'Why Pine? Please refrain from using AI.', 'Why Pine? Do not use ChatGPT.',
    'Please describe any accommodations you need.', 'If yes, describe your work.',
    'How would you like your pronouns to appear?', 'Describe your work authorization.', 'Please describe your disability.',
])
def test_restricted_prompts_do_not_reach_the_writer(label):
    assert not model_question(prompt(label), JOB, {})


def test_supersede_automatic_examples_but_never_user_edits():
    from types import SimpleNamespace

    form = SimpleNamespace(fields=[prompt('Why Pine?')])
    for source in ('profile draft', 'review draft', 'draft unavailable', 'job_answer', 'model draft'):
        answer = Answer(source=source, value='I shipped a report.' if source != 'draft unavailable' else None)
        fields = draft_questions(form, dict(job=JOB, answers={'q': answer.model_dump()}))
        assert bool(fields) == (source in ('profile draft', 'review draft', 'draft unavailable'))


def test_new_writer_retries_missing_essays_once_without_replacing_saved_answers():
    from types import SimpleNamespace
    from career_agent.apply_deck import ANSWER_DRAFT_VERSION

    form = SimpleNamespace(fields=[prompt('Why Pine?')])
    card = dict(job=JOB, answer_draft_version=4, answers={'q': Answer(source='draft unavailable').model_dump()})
    assert draft_questions(form, card) == form.fields
    card['answer_draft_version'] = ANSWER_DRAFT_VERSION
    assert not draft_questions(form, card)
    card['answer_draft_version'] = 4
    for source in ('job_answer', 'model draft'):
        card['answers']['q'] = Answer(source=source, value='I would like to build the maps.').model_dump()
        assert not draft_questions(form, card)


def test_refresh_only_versioned_unconfirmed_evidence_backed_prose():
    from types import SimpleNamespace
    from career_agent.apply_deck import ANSWER_DRAFT_VERSION

    form = SimpleNamespace(fields=[prompt('Why Pine?')])
    old = Answer(source='model draft', value='I would map trails.', evidence=[dict(id='a', quote='Mapped trails.')])
    card = dict(job=JOB, answer_draft_version=ANSWER_DRAFT_VERSION - 1, answers={'q': old.model_dump()})
    assert draft_questions(form, card) == form.fields
    for key, value in [('source', 'job_answer'), ('needs_review', False), ('evidence', [])]:
        card['answers']['q'] = {**old.model_dump(), key: value}
        assert not draft_questions(form, card)
    card['answers']['q'] = old.model_dump()
    for version in (None, ANSWER_DRAFT_VERSION, ANSWER_DRAFT_VERSION + 1):
        card['answer_draft_version'] = version
        assert not draft_questions(form, card)


@pytest.mark.parametrize('label', [
    'Tell us about your security clearance.',
    'Describe your work authorization.',
    'Do you have a valid driver’s licence?',
    'Can you perform all essential functions?',
])
def test_eligibility_goes_to_neither_model(label):
    field = prompt(label)
    assert not model_question(field, JOB, {})
    assert not model_question(field, JOB, {}, from_notes=True)
    assert not factual(field, JOB)


def test_documented_outcome_reaches_review_without_a_writer_call():
    from types import SimpleNamespace
    from career_agent.deck_written import written_drafts
    from test_deck_written import profile

    candidate = profile('Built a scheduler and reduced delivery delays.', 'Engineer')
    form = SimpleNamespace(fields=[prompt('What exceptional work have you done?')])
    card = dict(job=JOB, answers={'q': Answer().model_dump()})
    assert not draft_questions(form, card, candidate)
    answer = written_drafts(form, JOB, card['answers'], candidate)['q']
    assert answer['value'] == 'I built a scheduler and reduced delivery delays.'
    assert answer['needs_review'] and answer['evidence']
    form.fields = [prompt('What exceptional work have you done in oncology?')]
    assert draft_questions(form, card, candidate) == form.fields

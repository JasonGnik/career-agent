import pytest

from career_agent.answer_fill import factual
from career_agent.application_judgment import normalize
from career_agent.ats_drafting import Answer
from career_agent.deck_profile_answers import education_answer
from test_deck_sensitive_review import URL, field, prepare, store
from test_review_drafts import fact


TARGET = field('When is your expected graduation date for your Ph.D.?')
BACHELOR = [fact('education.one.degree', 'Bachelor of Science'), fact('education.one.dates', 'May 2020')]
PHD = [fact('education.two.degree', 'PhD in Economics'), fact('education.two.dates', 'June 2030')]


def graduation(rows, question=TARGET):
    return education_answer(question, normalize(question.label).rstrip('?.: '), rows)


def test_doctoral_deadline_never_uses_the_undergraduate_graduation():
    result = graduation(BACHELOR)
    assert result.needs_review and result.value == 'N/A'
    assert 'pursuing' in result.reason
    assert {item['id'] for item in result.evidence} == {item['id'] for item in BACHELOR}
    result = graduation(BACHELOR + PHD)
    assert result.needs_review and result.value == 'June 2030'
    assert {item['id'] for item in result.evidence} == {item['id'] for item in PHD}
    assert graduation([]) is None
    assert graduation(BACHELOR + PHD[:1]) is None
    assert graduation(BACHELOR, TARGET.model_copy(update={'type': 'date'})) is None
    assert graduation([fact('education.one.degree', 'Unknown'), BACHELOR[1]]) is None
    assert not factual(TARGET, {'company': 'Example'})
    assert not factual(field('What is your target graduation date for your PhD?'), {'company': 'Example'})


@pytest.mark.parametrize('prompt', [
    'Is the college you currently attend located in the US?',
    'Is your academic advisor supportive of a residency?',
])
def test_prior_school_does_not_establish_current_eligibility_or_advisor_support(store, prompt):
    question = field(prompt, 'boolean')
    assert not factual(question, {'company': 'Example'})
    old = Answer(value='Yes', source='model draft')
    card = prepare(store, URL, question, answers={question.id: old})
    answer = card['answers'][question.id]
    assert answer['value'] is None and answer['needs_review']
    assert card['missing_labels'] == [[prompt]]
    assert answer['reason']
    saved = Answer(value='No', source='job_answer')
    card = prepare(store, URL, question, answers={question.id: saved})
    assert card['answers'][question.id]['value'] == 'No'


@pytest.mark.parametrize('separator', [' - ', '–', ' — ', ' to '])
def test_education_period_answers_use_the_end_and_keep_the_original_evidence(separator):
    period = fact('education.one.dates', 'September 2016' + separator + 'May 2020')
    rows = [BACHELOR[0], period]
    menu = field('Graduation year', 'single_select',
                 options=[dict(value='a', label='2016'), dict(value='b', label='2020')])
    answer = graduation(rows, menu)
    assert answer.value == 'b'
    assert period['quote'] in [item['quote'] for item in answer.evidence]
    assert graduation(rows, field('Graduation date')).value == 'May 2020'
    assert graduation(rows).value == 'N/A'


@pytest.mark.parametrize('period', ['May 2020 - Present', 'May 2020 - June 2019', 'May 2020 - May 2099'])
def test_unfinished_or_inconsistent_period_does_not_establish_graduation(period):
    rows = [BACHELOR[0], fact('education.one.dates', period)]
    assert graduation(rows, field('Graduation year')) is None
    assert graduation(rows) is None

import pytest

from career_agent.review_drafts import unanswered_prompt
from test_deck_sensitive_review import URL, field, prepare, store
from test_deck_written import profile
from test_written_responses import answer


@pytest.mark.parametrize('label,description,word', [
    ('Location', 'Please indicate your country of tax residency.', 'tax residency'),
    ('ACT Score', '', 'ACT'),
    ('Language Skill(s)', '', 'languages'),
    ('List any aliases', '', 'names'),
    ('Are you able to perform the essential functions?', '', 'duties'),
    ('Do you need visa sponsorship?', '', 'country'),
    ('Why this job? Do not use AI.', '', 'own words'),
    ('Applicant Arbitration Agreement', '', 'accept'),
])
def test_ask_for_the_missing_fact_without_selecting_a_response(label, description, word):
    prompt = unanswered_prompt(field(label, description=description))
    assert word in prompt and '?' in prompt and '\n' not in prompt


def test_card_explains_an_unmatched_required_menu(store):
    question = field('Please select all licenses and certifications you currently hold.', 'multi_select',
                     options=[dict(value='none', label='NONE'), dict(value='a', label='Professional License')])
    card = prepare(store, URL, question)
    response = card['answers'][question.id]
    assert response['needs_review'] and not response['value']
    assert 'Which listed licenses' in response['reason']


def test_request_interview_details_without_asserting_a_disability_or_ability():
    applicant = profile('Built reports for the operations team.', 'Analyst')
    q = 'Do you require any reasonable accommodations for your interviews?'
    assert 'interview format' in answer(q, applicant)
    assert answer(q + ' Do not use AI.', applicant) is None

import pytest

from career_agent.ats_schema import FormField, Option
from career_agent.deck_answers import ApplyProfile
from career_agent.workday_fields import workday_contract_draft, workday_eligibility


@pytest.mark.parametrize('question,pick', [
    ('Are you authorized to work in the country in which you are applying?', 'Y'),
    ('Are you legally authorized to work in the country in which the position is located?', 'Y'),
    ('Are you authorized to be lawfully employed in the U.S.?', 'Y'),
    ('Will you now, or in the future, require sponsorship to legally work in the country where this role is located?', 'N'),
    ('Do you now or in the future require sponsorship to work where this job is located (e.g. H-1B, etc.)?', 'N'),
    ('Will you now or in the future require employment sponsorship (e.g. visa, work permit) in the country '
     'in which the position is located?\u200b', 'N'),
])
def test_local_work_question_requires_all_us_facts(question, pick):
    field = FormField(id='field', name='formField-example', label=question, required=True,
                      type='single_select', raw_type='prompt', section='Application Questions 1',
                      options=[Option(value='N', label='No'), Option(value='Y', label='Yes')])
    facts = dict(_posting_country='United States', _work_status='us_citizen',
                 visa_sponsorship={'United States': False}, work_authorization={'United States': True})
    assert workday_eligibility(field, facts).value == pick
    for k in facts:
        assert not workday_eligibility(field, {key: v for key, v in facts.items() if key != k})
    assert not workday_eligibility(field.model_copy(update={'label':question + ' And can you drive?'}), facts)
    assert not workday_eligibility(field.model_copy(update={'description':'Includes a license check.'}), facts)


def test_unpriced_open_salary_prompt_proposes_discussion_only():
    field = FormField(id='pay', name='pay', label='What are your salary expectations?', required=True,
                      type='textarea', raw_type='textarea', section='Application Questions 1')
    profile = dict(answer_preferences=dict(draft_unverified=True, accept_compensation=True))
    job = dict(title='Example', location='', description='', salary='USD 20 - 25 per hour')
    answer = workday_contract_draft(field, job, profile, ApplyProfile())
    assert answer.needs_review and 'discuss' in answer.value and not any(c.isdigit() for c in answer.value)
    assert not workday_contract_draft(field, job, {}, ApplyProfile())
    assert not workday_contract_draft(field.model_copy(update={'type':'number'}), job, profile, ApplyProfile())

import pytest

from career_agent.ats_drafting import Answer
from career_agent.ats_schema import FormField, Option
from career_agent.deck_answers import ApplyProfile
from career_agent.workday_fields import field_answer


RIGHT = 'Do you currently have a legal right to work in the U.S.?'


def draft(rights, label=RIGHT, choices=('No', 'Yes'), *, extra=None, **context):
    field = FormField(id='right', name='formField-right', label=label, type='single_select',
                      raw_type='prompt', required=True, section='Application Questions 1',
                      options=[Option(label=s, value=str(i)) for i, s in enumerate(choices)], **context)
    profile = {'country': 'United States', 'work_authorization': rights, **(extra or {})}
    return field_answer(field, Answer(), field.section, profile, ApplyProfile(), [])


@pytest.mark.parametrize('authorized,pick', [(True, '1'), (False, '0')])
def test_current_us_work_right_uses_exact_country_answer(authorized, pick):
    answer = draft({'United States': authorized, 'Canada': not authorized})
    assert answer.value == pick and not answer.needs_review
    assert answer.source == 'profile.work_authorization.United States'


@pytest.mark.parametrize('rights', [{}, {'Canada': True}, {'United States': 'yes'},
                                    {'United States': True, 'US': False}])
def test_current_us_work_right_requires_unambiguous_country_fact(rights):
    assert draft(rights).value is None


@pytest.mark.parametrize('changes', [
    {'label': RIGHT.replace('U.S.', 'UK')},
    {'label': RIGHT.replace('U.S.', 'U.S. now and in the future')},
    {'description': 'Without current or future sponsorship.'},
    {'choices': ('No', 'Yes, without sponsorship')},
    {'choices': ('Yes', 'Yes', 'No')},
])
def test_current_us_work_right_does_not_generalize_to_other_conditions(changes):
    assert draft({'United States': True}, **changes).value is None


POSTING_RIGHT = ('Are you legally authorized to work in the country in which this position is located?'
                 'Note: You may be required to provide evidence of your right to work prior to or upon '
                 'starting employment. This may include but is not limited to a passport, national identity '
                 'document, visa, work permit, or residency document depending on the country.')
SUPPORT = ('Will you now or in the future require the company to sponsor or support a visa, work permit, '
           'or other work authorization?')
UNRESTRICTED = 'Yes, I am authorized to work in this country without any restrictions'
NO_SUPPORT = 'No, I do not require sponsorship or work authorization support'
US_JOB = dict(_posting_country='United States', _work_status='us_citizen', visa_sponsorship={'United States': False})


@pytest.mark.parametrize('question,options', [
    (POSTING_RIGHT, ['Yes, with restrictions', UNRESTRICTED, 'No']),
    (SUPPORT, ['Yes, currently', NO_SUPPORT, 'Yes, in the future']),
])
def test_unrestricted_us_work_requires_matching_job_and_interview_facts(question, options):
    rights = {'United States': True}
    answer = draft(rights, question, options, extra=US_JOB)
    assert answer.value == '1' and not answer.needs_review
    assert draft(rights, question, options, extra={**US_JOB, '_posting_country': 'Canada'}).value is None
    assert draft(rights, question, options, extra={**US_JOB, '_work_status': None}).value is None
    assert draft(rights, question, options, extra={**US_JOB, 'visa_sponsorship': {}}).value is None
    assert draft({'United States': False}, question, options, extra=US_JOB).value is None
    assert draft(rights, question + ' Do you have clearance?', options, extra=US_JOB).value is None
    assert draft(rights, question, [options[1], options[1]], extra=US_JOB).value is None


def test_no_restrictions_requires_explicit_negative_fact():
    question = ('Are you subject to any employment agreements that contain a non-compete or other restrictions '
                'with your current or most recent employer? If yes, you may be asked to provide a copy of this agreement.')
    assert draft({}, question, extra={'has_restrictive_agreement': False}).value == '0'
    assert draft({}, question, extra={'has_restrictive_agreement': True}).value is None
    assert draft({}, question).value is None

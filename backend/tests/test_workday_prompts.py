from career_agent.apply_deck import obsolete_proposal
from career_agent.ats_drafting import Answer
from career_agent.ats_schema import FormField
from career_agent.deck_answers import ApplyProfile
from career_agent.workday_fields import field_answer

PROFILE = dict(phone='555-0100', answer_preferences=dict(draft_unverified=True, agree_acknowledgements=True))


def propose(label, options, step='Application Questions', profile=PROFILE, facts=()):
    field = FormField(id='q', name='q', raw_type='prompt', type='single_select', required=True,
                      label=label, options=[dict(label=s, value=str(i)) for i, s in enumerate(options)])
    answer = field_answer(field, Answer(), step, profile, ApplyProfile(), facts)
    if answer.value:
        assert not obsolete_proposal(field, answer.source, 'Example')
    return answer


def test_reviewable_phone_assumption_requires_a_contact_and_unique_option():
    args = 'Phone Device Type', ['Landline', 'Mobile'], 'My Information'
    answer = propose(*args)
    assert answer.value == '1' and answer.needs_review
    assert not propose(*args, profile={}).value
    assert not propose(args[0], ['Mobile', 'Mobile'], args[2]).value


def test_optional_screening_is_a_draft_only_with_matching_preferences():
    question = 'HiredScore is optional and will not impact your eligibility. Would you like to opt out?'
    options = ['I would like to participate', 'I would like to opt out']
    answer = propose(question, options)
    assert answer.value == '0' and answer.needs_review
    assert not propose(question, options, profile={}).value
    assert not propose(question, ['Yes', 'No']).value
    assert not propose(question + ' Do you hold a license?', options).value


def test_prior_work_experience_uses_a_dated_role_only():
    args = 'Do you have prior work experience?', ['No', 'Yes']
    facts = [dict(key='experience.one.' + k, value=v)
             for k, v in dict(company='Example', title='Sales', start='May 2021', end='April 2022').items()]
    assert propose(*args, facts=facts).value == '1'
    assert not propose(*args).value
    assert not propose('Do you have prior work experience in finance?', args[1], facts=facts).value


def test_application_country_directions_and_consent_do_not_generalize():
    profile = dict(_posting_country='United States', _work_status='us_citizen',
                   visa_sponsorship={'United States': False}, work_authorization={'United States': True})
    questions = [
        'Are you legally authorized to work in the country in which you are applying?',
        'Will you now or in the future need sponsorship to work in the country in which you are applying?',
        'Do you now, or will you in the future, require sponsorship for a work visa?',
    ]
    for question, expected in zip(questions, ['1', '0', '0']):
        options = ['No', 'Yes']
        answer = propose(question, options, profile=profile)
        assert answer.value == expected and not answer.needs_review
        for change in [dict(_posting_country='Canada'), dict(_work_status=None), dict(visa_sponsorship={})]:
            assert not propose(question, options, profile=profile | change).value
        assert not propose(question + ' Do you have clearance?', options, profile=profile).value
        assert not propose(question, options + ['Other'], profile=profile).value

    label = 'We use AI for screening. Your participation is entirely voluntary.'
    options = ['No, I do not consent to the use of AI on this job application',
               'Yes, I consent to the use of AI on this job application']
    answer = propose(label, options)
    assert answer.value == '1' and answer.needs_review
    assert not propose(label, options, profile={}).value
    assert not propose(label, ['Yes', 'No']).value

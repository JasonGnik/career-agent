"""Only the candidate can personally sign, consent or attest on the current form."""
import pytest

from career_agent.ats_consent import (
    accept_authorized_acknowledgement, acknowledgement_yes, hispanic_or_latino_question,
    human_only, privacy_read_acknowledgement, restrictive_agreement_answer,
)
from career_agent.ats_drafting import draft_form
from career_agent.ats_schema import ApplicationForm, FormField, Option
from career_agent.career_interview import answer_question, next_questions
from career_agent.profile_projection import project_application
from test_ats_forms import CASES, load_form


@pytest.mark.parametrize('answer,value,asks_again', [
    ('No', False, False), ('Yes', True, False), ('Not sure', None, True), ('skip', None, False),
])
def test_restrictive_agreement_requires_a_direct_interview_answer(answer, value, asks_again):
    key = 'application.has_restrictive_agreement'
    fact = answer_question([], key, answer)
    assert fact['key'] == fact['source_ref'] == key
    assert fact['source_kind'] == 'interview' and fact['quote'] == answer
    assert fact['value'] is value and project_application([fact])['has_restrictive_agreement'] is value
    assert (key in {q['id'] for q in next_questions([fact])}) == asks_again


def test_factual_obligation_and_role_specific_impact_have_different_scopes():
    _, _, form = load_form(next(path for path in CASES if path.stem.startswith('airbnb-')))
    field = next(f for f in form.fields if 'non-compete' in f.label)
    assert not human_only(field)
    assert restrictive_agreement_answer(field.label, False, 'Airbnb') == 'No'
    assert restrictive_agreement_answer(field.label, False, 'Other employer') is None
    assert restrictive_agreement_answer(field.label, True, 'Airbnb') is None
    assert restrictive_agreement_answer(field.label, None, 'Airbnb') is None
    for answer in (True, False, None):
        assert restrictive_agreement_answer(
            'Are you currently subject to any non-compete or non-solicitation agreement?', answer, ''
        ) == {True: 'Yes', False: 'No', None: None}[answer]
    assert restrictive_agreement_answer('Are you bound by a non-compete agreement?', True, '') is None
    assert restrictive_agreement_answer('Will you sign a non-compete agreement?', False, '') is None


@pytest.mark.parametrize('changes', [
    {'label': 'Candidate AI Usage Attestation:'},
    {'label': 'I certify that the information I have supplied is accurate.'},
    {'label': 'Do you opt-in to receive recruiting text messages?'},
    {'label': 'Do you agree to the privacy policy?'},
    {'label': 'Do you accept our privacy policy?'},
    {'label': 'Is all the information true and correct?'},
    {'label': 'Would you like to receive future job alerts?'},
    {'name': 'textingConsent'},
    {'description': '<strong>I hereby</strong> authorize a background check.'},
    {'section': 'Applicant Arbitration Agreement'},
    {'options': [Option(label='I acknowledge receipt of this notice.', value='1')]},
    {'survey': True, 'description': 'By submitting your response, you agree to our Terms of Use.'},
])
def test_personal_decisions_ignore_even_an_explicit_saved_answer(changes):
    props = dict(id='question', name='question', label='Please select a response',
                 type='single_select', required=True, raw_type='select',
                 options=[Option(label='Yes', value='1')])
    field = FormField(**{**props, **changes})
    form = ApplicationForm(ats='greenhouse', board='test', job_id='1', title='Test',
                           apply_url='', source_url='', fields=[field])
    choice = field.options[0].label
    result = draft_form(form, {'answers': {field.label: choice, field.id: choice}}, {},
                        job_answers={field.id: choice}).answers[field.id]
    assert result.value is None and result.needs_review and result.reason


def test_personal_decisions_in_the_nine_captures_stay_blank_with_saved_choices():
    # Compare against the actual controls including Airbnb's notice in the options
    # of a generic "review the points below" prompt.
    ids = {'a90e16d2-baaf-4c31-b3e5-70b53f261040', '7fe82de7-a1d7-4d8a-95a5-e5cc9adc84ea',
           'question_70581081[]', 'question_70581087', 'question_68776718', 'question_68935515',
           'consent[marketing]'}
    seen = set()
    for path in CASES:
        _, _, form = load_form(path)
        controls = [f for f in form.fields if f.id in ids]
        saved = {f.id: f.options[0].label if f.options and f.type != 'boolean' else 'Yes' for f in controls}
        draft = draft_form(form, {'answers': saved}, {}, job_answers=saved)
        for field in controls:
            seen.add(field.id)
            answer = draft.answers[field.id]
            assert human_only(field) and answer.value is None and answer.needs_review
    assert seen == ids


def test_factual_non_compete_wordings_are_answerable():
    bound = ('Are you currently bound by any agreements with a current or former employer that include '
             'non-competition or non-solicitation provisions? Agreements that might have these kinds of '
             'provisions include but are not limited to employment agreements.')
    limit = 'Are you currently subject to a non-compete agreement that would limit or restrict your ability to work for Momentive Software?'
    for label in (bound, limit):
        field = FormField(id='x', name='x', label=label, type='boolean', required=True, raw_type='select')
        assert not human_only(field)
    assert restrictive_agreement_answer(bound, False, 'RSM') == 'No'
    assert restrictive_agreement_answer(limit, False, 'Momentive Software') == 'No'
    assert restrictive_agreement_answer(limit, False, 'Other Co') is None
    assert restrictive_agreement_answer('Will you sign a non-compete agreement?', False, '') is None


def test_privacy_read_acknowledgement_excludes_submission_certifications():
    ack = FormField(id='x', name='x', type='boolean', required=True, raw_type='checkbox',
                    label="By checking this box, you will declare that you read and understand Acme's privacy policy")
    agree = FormField(id='y', name='y', type='boolean', required=True, raw_type='checkbox',
                      label='Do you agree to the privacy policy?')
    certify = FormField(id='z', name='z', type='boolean', required=True, raw_type='checkbox',
                        label='I certify that this application is true and that I have read the privacy policy')
    assert privacy_read_acknowledgement(ack)
    assert not privacy_read_acknowledgement(agree)
    assert not privacy_read_acknowledgement(certify)


def _box(label, typ='boolean', required=True, options=None, description=''):
    opts = [Option(label=o, value=o) for o in (options or [])]
    return FormField(id='x', name='x', label=label, type=typ, required=required, raw_type='checkbox',
                     options=opts, description=description)


def test_hispanic_or_latino_question_matching():
    assert hispanic_or_latino_question('Hispanic or Latino')
    assert hispanic_or_latino_question('Are you Hispanic or Latino?')
    assert hispanic_or_latino_question('Hispanic/Latino')
    assert not hispanic_or_latino_question('Please select the ethnicity which most accurately describes how you identify yourself.')


def test_accept_authorized_certification_and_data_processing_boxes():
    certify = _box('I have read and agree to the terms listed above.')
    terms = _box('I consent to the above terms and conditions.')
    accurate = _box('I certify that the information I have supplied is accurate.')
    marketing = _box('Do you opt-in to receive recruiting text messages?')
    alerts = _box('Would you like to receive future job alerts?')
    assert accept_authorized_acknowledgement(certify) == 'certification'
    assert accept_authorized_acknowledgement(terms) == 'data_processing'
    assert accept_authorized_acknowledgement(accurate) == 'certification'
    assert acknowledgement_yes(certify) == 'Yes'
    assert accept_authorized_acknowledgement(marketing) is None
    assert accept_authorized_acknowledgement(alerts) is None
    optional = _box('I consent to the above terms and conditions.', required=False)
    assert accept_authorized_acknowledgement(optional) is None


def test_required_hispanic_uses_private_eeo_only_without_a_decline():
    from career_agent.workday_fields import required_private_eeo, field_answer, declines
    from career_agent.ats_drafting import Answer
    from career_agent.deck_answers import draft_answers, ApplyProfile, standard
    profile = {'eeo': {'hispanic_or_latino': 'Yes'}}
    required = FormField(id='h', name='formField-hispanicOrLatino', label='Hispanic or Latino',
                         type='single_select', required=True, raw_type='select', survey=True,
                         options=[Option(label='Select One', value=''), Option(label='Yes', value='Yes'),
                                  Option(label='No', value='No')])
    answer = required_private_eeo(required, profile)
    assert answer and answer.value == 'Yes' and answer.source.endswith('hispanic_or_latino')
    # Optional, or a decline option, must not use the private Yes.
    optional = required.model_copy(update={'required': False})
    assert required_private_eeo(optional, profile) is None
    with_decline = required.model_copy(update={
        'options': [Option(label='Yes', value='Yes'), Option(label='No', value='No'),
                    Option(label='I do not wish to answer', value='decline')]})
    assert required_private_eeo(with_decline, profile) is None
    declined = field_answer(with_decline, Answer(), 'Voluntary Disclosures', profile, ApplyProfile(eeo_policy='decline'), [])
    assert declined.value == 'decline'
    # Without a private fact, the required Yes/No stays blank.
    assert required_private_eeo(required, {}) is None


def test_self_identify_name_and_date_from_profile():
    from datetime import date
    from career_agent.ats_drafting import Answer
    from career_agent.deck_answers import ApplyProfile
    from career_agent.workday_fields import field_answer
    profile = {'first_name': 'Example', 'last_name': 'Candidate'}
    cfg = ApplyProfile()
    name = FormField(id='formField-name', name='formField-name', label='Name', type='text',
                     required=False, raw_type='text', survey=True)
    answer = field_answer(name, Answer(), 'Self Identify', profile, cfg, [])
    assert answer.value == 'Example Candidate' and answer.source == 'profile.name'
    month = FormField(id='dateSectionMonth-input', name='dateSectionMonth-input', label='Month',
                      type='unsupported', required=False, raw_type='text', survey=True)
    answer = field_answer(month, Answer(), 'Self Identify', profile, cfg, [])
    assert answer.value == str(date.today().month) and answer.source == 'today'
    employee = FormField(id='formField-employeeId', name='formField-employeeId',
                         label='Employee ID (if applicable)', type='text', required=False, raw_type='text',
                         survey=True)
    assert field_answer(employee, Answer(), 'Self Identify', profile, cfg, []).value is None
    decline = FormField(id='formField-disabilityStatus-3', name='formField-disabilityStatus-3',
                        label='I do not want to answer', type='boolean', required=False, raw_type='checkbox',
                        survey=True)
    answer = field_answer(decline, Answer(), 'Self Identify', profile, cfg, [])
    assert answer.value == 'Yes' and answer.source == 'profile.eeo_policy'


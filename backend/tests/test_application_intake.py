import pytest

from career_agent.ats_drafting import draft_evidence, draft_form
from career_agent.ats_schema import ApplicationForm, FormField, Option
from career_agent.form_questions import field_key
from career_agent.interview_intake import Turn, interview
from career_agent.interview_text import extract
from career_agent.profile_facts import profile_facts
from career_agent.profile_projection import project_application
from career_agent.store import Store


def test_reference_does_not_replace_the_candidate_or_consent_to_contact():
    assert extract('My reference is Sample Colleague, mentor, mentor@example.test. Email me@example.test.') == {
        'email': 'me@example.test', 'reference': 'Sample Colleague, mentor, mentor@example.test'}
    assert extract('Sample Colleague, mentor, mentor@example.test', 'reference') == {
        'reference': 'Sample Colleague, mentor, mentor@example.test'}
    assert extract('skip', 'eeo_gender') == {}
    assert extract('prefer not to say', 'eeo_gender') == {'eeo_gender': 'Decline to answer'}
    assert extract('GitHub example.test/profile. Portfolio example.test/work.') == {
        'github_url': 'https://example.test/profile', 'portfolio_url': 'https://example.test/work'}


def control(label, kind='boolean', **kwargs):
    return FormField(id=label, name=label, label=label, required=True, type=kind, raw_type=kind, **kwargs)


def fill_required(send):
    for message in [
        'My name is Sample Candidate. Email sample@example.test. Phone 312 555 0199. '
        'I live in Chicago, Illinois, United States. Experience I test software.',
        'I want QA engineer roles. Locations Chicago. Work modes hybrid. I have five years of experience and need at least $90k.',
        'I can travel up to 25%, but prefer 10%. Extra years two. Levels Associate. Employment types Full time.',
        'I am a US citizen. I do not need sponsorship. No clearance. Willing to get clearance yes.',
        'Start date 2030-06-12. Notice period two weeks. Willing to relocate no. 12 per day. Highest degree Bachelor.',
    ]:
        send(text=message)


def test_dictated_history_keeps_entries_separate_through_edit_confirm_and_reload(tmp_path):
    store = Store(tmp_path)

    def send(**kwargs):
        return interview(store, 'synthetic', Turn(**kwargs))

    fill_required(send)
    jobs = ('I worked as a tester at Example Labs from May 2020 to June 2022 '
            'and then I worked as an analyst at Example Systems from March 2023 to April 2025.')
    send(text=jobs)
    send(text=jobs)
    send(text='I earned an MS in Physics from Example State in April 2022. '
              'I also earned a BS in Science from Sample College in May 2019.')
    send(focus='reference', text='My reference is Sample Colleague, mentor, mentor@example.test. '
         'My second reference is Example Manager. Their email is boss@example.test.')
    draft = interview(store, 'synthetic')
    assert not draft['issues'] and not draft['missing']
    assert not profile_facts(store, 'synthetic')
    assert draft['fields']['experience.interview2.title']['label'] == 'Previous title 2'
    assert 'experience.interview3.title' not in draft['fields']
    send(focus='experience.interview2.title', text='Senior analyst')
    send(edits={'education.interview2.discipline': 'Computer Science'})
    send(confirm=True)
    state = interview(store, 'synthetic')
    assert state['confirmed']
    values = state['values']
    assert values['previous_title'] == 'tester'
    assert values['experience.interview2.title'] == 'Senior analyst'
    assert values['experience.interview2.end'] == 'April 2025'
    assert values['school'] == 'Example State'
    assert values['degree.held'] == 'master'
    assert values['education.interview2.school'] == 'Sample College'
    assert values['education.interview2.discipline'] == 'Computer Science'
    assert values['reference'] == 'Sample Colleague, mentor, mentor@example.test'
    assert values['references.interview2.contact'] == 'Example Manager. Their email is boss@example.test'
    assert values['email'] == 'sample@example.test'
    assert project_application(profile_facts(store, 'synthetic'))['recent_company'] == 'Example Systems'
    more = send(text='Before that, I worked as an intern at Example Studio from 2017 to 2019. '
                'Another reference is Sample Peer, peer@example.test.')
    assert more['values']['experience.interview3.company'] == 'Example Studio'
    assert more['values']['references.interview3.contact'] == 'Sample Peer, peer@example.test'
    assert not more['confirmed']


def test_scoped_replies_require_confirmation_and_match_only_the_unchanged_question(tmp_path):
    store = Store(tmp_path)
    scope = 'synthetic'
    where = control('Which country do you intend to work from?', 'location')
    sponsor = control('Will you require sponsorship to work in this location?')
    language = control('Are you fluent in French?', 'single_select', options=[
        Option(label='Yes', value='y'), Option(label='No', value='n')])
    gender = control('Gender', 'single_select', survey=True, options=[Option(label='Prefer not to say', value='x')])
    form = ApplicationForm(ats='ashby', board='example', job_id='demo', title='Example',
                           locations=['Spain', 'France'], apply_url='https://example.test/apply', source_url='',
                           fields=[where, sponsor, language, gender, control('I agree to the terms'),
                                   control('No', 'textarea'), control('Anything else?', 'text')])
    store.put(scope, 'apply_card', 'finder-1', dict(
        job={'company': 'Example'}, form=form.model_dump(), status='needs_you',
        answers={'Anything else?': {'value': 'Already answered'}}))

    def send(**kwargs):
        return interview(store, scope, Turn(**kwargs))

    fill_required(send)
    state = send(text='I worked as a tester at Example Labs from May 2020 to June 2022. '
                 'I earned a BS in Science from Sample College in May 2019. Gender prefer not to say.')
    assert not state['missing'] and not state['issues']
    address, language_key = field_key(form, where), field_key(form, language)
    assert [k for k in state['optional'] if k.startswith('form_')] == [address, language_key]
    assert not send(focus=language_key, text='probably yes')['changed']
    with pytest.raises(ValueError):
        send(edits={language_key: 'maybe'})
    send(focus=language_key, text='No.')
    state = send(focus=address, text='Spain')
    sponsorship_key = field_key(form, sponsor, 'Spain')
    assert sponsorship_key in state['optional']
    send(focus=sponsorship_key, text='Yes')
    assert not profile_facts(store, scope)
    send(confirm=True)
    facts = profile_facts(store, scope)
    profile = project_application(facts)
    evidence = draft_evidence(facts, profile)
    assert profile['recent_company'] == 'Example Labs'
    assert profile['eeo'] == {'gender': 'Decline to answer'}
    assert interview(store, scope)['values']['eeo_gender'] == 'Decline to answer'
    assert any(f['key'] == 'education.interview.discipline' and f['value'] == 'Science' for f in facts)
    answers = draft_form(form, profile, {}, fact_evidence=evidence).answers
    assert answers[gender.id].value == 'x' and answers[gender.id].needs_review
    assert answers[language.id].value == 'n' and not answers[language.id].needs_review
    assert answers[sponsor.id].value == 'Yes'
    for changed in (form.model_copy(update={'job_id': 'another'}),
                    form.model_copy(update={'fields': [language.model_copy(update={'label': 'Fluent in German?'})]})):
        assert draft_form(changed, profile, {}, fact_evidence=evidence).answers[language.id].value is None
    state = send(focus=address, text='France')
    assert sponsorship_key not in state['fields'] and field_key(form, sponsor, 'France') in state['optional']
    send(confirm=True)
    evidence = draft_evidence(profile_facts(store, scope), profile)
    assert draft_form(form, profile, {}, fact_evidence=evidence).answers[sponsor.id].value is None


def test_conflicting_references_never_become_candidate_contacts():
    from career_agent.interview_text import interpret

    answers, conflicts = interpret('Reference mentor@example.test. Reference other@example.test.')
    assert answers == {}
    assert conflicts == {'reference'}


def test_reference_continuations_are_private_and_refusals_stay_empty():
    reply = 'My reference is Sample Colleague. Their email is colleague@example.test and their number is 312 555 0199.'
    assert set(extract(reply)) == {'reference'}
    assert set(extract('Uh reference Sample Colleague, colleague@example.test, 312 555 0199.')) == {'reference'}
    assert not extract("I don't want to answer this one", 'eeo_gender')
    assert extract("I earned a bachelor's in Math from Example College in May 2020")['degree.held'] == 'bachelor'


def test_country_label_scopes_a_confirmed_reply_even_when_option_values_are_codes():
    from career_agent.deck_answers import resolve_selected_sponsorship

    where = control('Which country do you intend to work from?', 'single_select',
                    options=[Option(value='es', label='Spain')])
    sponsor = control('Will you require sponsorship to work in this location?')
    form = ApplicationForm(ats='ashby', board='example', job_id='demo', title='Example',
                           locations=['Spain'], apply_url='https://example.test/apply', source_url='',
                           fields=[where, sponsor])
    answers = {where.id: dict(value='es', needs_review=False),
               sponsor.id: dict(value='Yes', source='profile.application.response.' + field_key(form, sponsor, 'Spain'))}
    resolve_selected_sponsorship(form, {'company': 'Example'}, answers, {}, {})
    assert answers[sponsor.id]['value'] == 'Yes'


def test_status_is_not_a_job_title():
    assert extract("I'm a US citizen at the moment") == {'work_authorization.status': 'us_citizen'}


def test_recognition_can_drop_past_tense_on_dated_jobs():
    roles = extract('I work as a tester at Example Labs from 2020 to 2022 '
                    'and then I work as a designer at Example Studio from 2022 to 2024.')
    assert roles['previous_company'] == 'Example Labs'
    assert roles['experience.interview2.company'] == 'Example Studio'
    assert 'current_company' not in roles


def test_profile_reuses_application_answers_and_preserves_explicit_opt_out(tmp_path):
    store = Store(tmp_path)

    def send(**kwargs):
        return interview(store, 'synthetic', Turn(**kwargs))

    fill_required(send)
    values = interview(store, 'synthetic')['values']
    assert values['willing_to_relocate'] is False
    assert values['draft_unverified'] is True
    for key in ('willing_any_location', 'accept_compensation', 'agree_acknowledgements', 'no_referrals', 'no_conflicts'):
        assert values[key] is False
    answers = dict(date_of_birth='1994-02-14', gpa='3.25', linkedin_url='https://linkedin.com/in/sample',
                   preferred_name='Sam', languages='English, French', criminal_history=False, ever_held_clearance=False,
                   accept_compensation=True, willing_any_location=False, agree_acknowledgements=False,
                   eeo_pronouns='They/them',
                   eeo_transgender='Decline to answer')
    draft = send(edits=answers)
    assert draft['values']['accept_compensation'] is True
    assert not profile_facts(store, 'synthetic')
    send(confirm=True)
    state = interview(store, 'synthetic')
    assert state['confirmed']
    assert answers.items() <= state['values'].items()
    profile = project_application(profile_facts(store, 'synthetic'))
    assert profile['eeo'] == {'pronouns': 'They/them', 'transgender': 'Decline to answer'}
    assert {'gpa': '3.25', 'criminal_history': False, 'ever_held_clearance': False, 'willing_any_location': False,
            'address_type': 'Home', 'accept_compensation': True, 'agree_acknowledgements': False}.items() <= profile['answer_preferences'].items()
    send(edits={'ever_held_clearance': None, 'gpa': None, 'criminal_history': None, 'date_of_birth': None, 'eeo_pronouns': None})
    send(confirm=True)
    assert not {'ever_held_clearance', 'gpa', 'date_of_birth', 'criminal_history', 'eeo_pronouns'} & interview(store, 'synthetic')['values'].keys()


@pytest.mark.parametrize('key,value', [('date_of_birth', '2001-02-29'), ('date_of_birth', '2999-01-01'),
                                       ('gpa', 'good'), ('criminal_history', 'yes'), ('no_referrals', 'no')])
def test_rejects_invalid_application_answers(tmp_path, key, value):
    with pytest.raises(ValueError):
        interview(Store(tmp_path), 'synthetic', Turn(edits={key: value}))


def test_saved_linkedin_website_supplies_profile_until_explicitly_overridden(tmp_path):
    from career_agent.career_interview import next_questions
    from career_agent.deck_answers import load_profile

    store = Store(tmp_path)

    def send(**kwargs):
        return interview(store, 'synthetic', Turn(**kwargs))

    fill_required(send)
    url = 'https://uk.linkedin.com/in/sample-analyst/'
    send(edits={'website': url})
    send(confirm=True)
    assert interview(store, 'synthetic')['values']['linkedin_url'] == url
    assert 'identity.linkedin_url' not in {q['id'] for q in next_questions(profile_facts(store, 'synthetic'))}
    assert load_profile(store, 'synthetic')[0]['linkedin_url'] == url
    send(edits={'linkedin_url': 'linkedin.com/in/new-profile'})
    send(confirm=True)
    assert load_profile(store, 'synthetic')[0]['linkedin_url'] == 'https://linkedin.com/in/new-profile'
    send(edits={'linkedin_url': None})
    send(confirm=True)
    assert not load_profile(store, 'synthetic')[0]['linkedin_url']
    assert 'linkedin_url' in interview(store, 'synthetic')['optional']


@pytest.mark.parametrize('url', [
    'https://linkedin.com.example.test/in/user', 'https://linkedin.com/company/studio',
    'https://sample@linkedin.com/in/other', 'https://example.test',
])
def test_unrelated_websites_do_not_become_linkedin_profiles(tmp_path, url):
    from career_agent.profile_facts import save_compatibility_profile

    store = Store(tmp_path)
    save_compatibility_profile(store, 'synthetic', {'website': url})
    assert 'linkedin_url' in interview(store, 'synthetic')['optional']
    with pytest.raises(ValueError):
        interview(store, 'synthetic', Turn(edits={'linkedin_url': url}))

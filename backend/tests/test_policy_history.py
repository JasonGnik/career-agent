"""Reusable answers on fresh and previously cached cards."""
import pytest

from career_agent.apply_deck import deck
from career_agent.ats_consent import policy_read_confirmation
from career_agent.ats_drafting import Answer
from career_agent.ats_schema import FormField, parse_posting
from career_agent.deck_answers import (
    ApplyProfile,
    answer_memory,
    draft_answers,
    load_profile,
    refresh_profile_answers,
    remember_answer,
)
from career_agent.deck_intake import intake, save_intake
from career_agent.deck_offline import fixture_schema
from career_agent.employment_history import previous_employer_answer
from career_agent.finder.backlog import Backlog
from career_agent.intake_claims import office_preference
from career_agent.store import Store, now

URL = 'https://job-boards.greenhouse.io/example/jobs/1'
JOB = {'company': 'Northwind', 'title': 'Analyst', 'url': URL, 'employer_url': URL, 'ats': 'greenhouse', 'location': 'United States'}
RESUME = {'key': 'experience.first.company', 'value': 'Northwind', 'quote': 'Engineer at Northwind',
              'id': 'source-row', 'source_kind': 'resume', 'source_ref': 'first-document'}


def question(label, *options, description='', multiple=False):
    kind = ('multi_select' if multiple else 'single_select') if options else 'boolean'
    return FormField(id='test', name='question', label=label, raw_type=kind, type=kind, required=True,
                     options=[{'label': o, 'value': str(i)} for i, o in enumerate(options)], description=description)


def form(field):
    return fixture_schema(parse_posting(URL)).model_copy(update={'fields': [field]})


@pytest.mark.parametrize('label,expected', [
    ('Have you worked here before?', 'Yes'),
    ('Have you been employed by Northwind Inc.?', 'Yes'),
    ('Have you ever worked at or consulted for Coast?', 'No'),
    ('Have you ever worked as a contractor for Coast?', 'No'),
    ('Have you ever been an intern at Coast?', 'No'),
    ('Have you previously been employed by Coast or any of its affiliates?', None),
    ('Have you previously worked for Northwind Labs?', None),
    ('Have you ever worked for River (formerly Sun)?', None),
])
def test_infer_history(label, expected):
    answer = previous_employer_answer(question(label), 'Northwind', {}, ApplyProfile(), [RESUME])
    assert answer.value == expected
    assert answer.needs_review == (expected != 'No')
    assert answer.evidence == [{key: RESUME[key] for key in ('id', 'quote', 'source_kind', 'source_ref')}]


@pytest.mark.parametrize('label', [
    'Have you ever interviewed at Coast?', 'Have you ever worked for nonprofits?',
    'Have you worked for or interviewed with Coast?', 'Have you ever applied or worked here?',
    'Have you worked at a large startup?', 'Have you worked with this company?',
    'Have you worked at scale?', 'Have you worked for free?', 'Have you worked at night?',
    'Have you worked for more than two clients?', 'Have you worked for Coast and signed an NDA?',
])
def test_never_invent_unknown_facts(label):
    assert previous_employer_answer(question(label), 'Northwind', {}, ApplyProfile(), [RESUME]) is None


@pytest.mark.parametrize('label', [
    'This is a hybrid role. Are you willing to sign a non-compete?',
    'Are you willing to work in the office and provide proof of citizenship?',
    'This role is hybrid. Can you commit to a two-year contract?',
    'Are you willing to work in-office and are you over 18?',
    'The team works on-site. Are you comfortable using Python?',
])
def test_office_preference_is_only_for_work_arrangements(label):
    assert not office_preference(question(label))


def test_office_preference_can_refer_to_the_described_arrangement():
    assert office_preference(question('The team works on-site. Are you comfortable with this arrangement?'))


def test_no_whole_history_inference_from_one_current_position():
    field = question('Have you worked for Northwind?')
    assert previous_employer_answer(field, 'Northwind', {}, ApplyProfile(), []) is None
    assert previous_employer_answer(field, 'Northwind', {'current_company': 'Other'}, ApplyProfile(), []) is None


@pytest.mark.parametrize('target,prior', [('Twitter', 'X Corp.'), ('X', 'Twitter'),
                                          ('Pine Group', 'Pine Healthcare')])
def test_ambiguous_names_need_review(target, prior):
    answer = previous_employer_answer(question(f'Have you worked at {target}?'), target, {},
                                      ApplyProfile(previous_employers=[prior]), [])
    assert answer.value is None and answer.needs_review


@pytest.mark.parametrize('multiple', [True, False])
def test_multiple_employers_with_specific_choices(multiple):
    field = question('Comet & Galaxy Employment History', 'I have never worked for Comet, Galaxy, X, or Twitter',
                     'Current employee', 'Former employee', 'Contractor or intern', multiple=multiple)
    answer = previous_employer_answer(field, 'Comet', {}, ApplyProfile(), [RESUME])
    assert not answer.needs_review and answer.value == (['0'] if multiple else '0')
    answer = previous_employer_answer(field, 'Comet', {}, ApplyProfile(previous_employers=['Twitter']), [])
    assert answer.needs_review and answer.value is None


def test_named_company_is_not_a_generic_category():
    field = question('Have you ever been employed by Pine Companies, LLC?', 'Never worked there', 'Yes')
    answer = previous_employer_answer(field, 'Pine Companies', {}, ApplyProfile(), [RESUME])
    assert answer.value == '0' and not answer.needs_review


def test_remember_interview_history_per_employer(tmp_path):
    store = Store(tmp_path)
    field = question('Have you interviewed at Northwind before?')
    profile, files, cfg = load_profile(store, 'one')
    cfg.previous_employers = ['Northwind']
    questions = form(field)
    first, _ = draft_answers(store, 'one', questions, JOB, profile, files, cfg)
    assert first[field.id].value is None
    with store.db() as db:
        remember_answer(db, 'one', field, JOB, 'No', finder_id=4, stamp=now())
    later = question('Have you ever interviewed with us?', 'Yes', 'No')
    second, _ = draft_answers(store, 'one', form(later), {**JOB, 'url': URL + '2', 'employer_url': URL + '2'},
                              profile, files, cfg)
    assert second[later.id].value == '1' and second[later.id].evidence[0]['finder_id'] == 4
    other, _ = draft_answers(store, 'one', form(later), {**JOB, 'company': 'Other'}, profile, files, cfg)
    assert other[later.id].value is None
    assert answer_memory(store, 'two') == {}


@pytest.mark.parametrize('extra', [
    'I agree to binding arbitration.', 'I consent to contact.', 'Share my data with other companies.',
    'I also certify that everything is accurate.', 'I will comply with additional terms.',
    'I have not read it.', 'Transfer my data overseas.',
    'Are you a US citizen?', 'Can you work here?', 'I am eligible to work.',
])
def test_read_confirmation_excludes_new_commitments(extra):
    field = question('I have read the privacy policy.', description=extra)
    assert policy_read_confirmation(field) is None


def test_read_confirmation_excludes_mixed_questions():
    assert policy_read_confirmation(question('Have you read the policy and are you a US citizen?')) is None


@pytest.mark.parametrize('field,expected', [
    (question('Have you read and understood our guidelines?'), 'Yes'),
    (question('Can you confirm you have read our privacy policy?'), 'Yes'),
    (question('Privacy notice', 'I acknowledge', multiple=True), ['0']),
    (question('AI policy', 'No', 'Yes', description='Confirm your understanding of our <b>AI partnership</b> guidelines.'), '1'),
])
def test_policy_default_off_switch_and_explicit_edits(tmp_path, field, expected):
    store = Store(tmp_path)
    for scope in ['first', 'second']:
        profile, files, cfg = load_profile(store, scope)
        answers, _ = draft_answers(store, scope, form(field), JOB, profile, files, cfg)
        answer = answers[field.id]
        assert answer.value == expected and not answer.needs_review
        assert answer.evidence[0]['source_kind'] == 'standing_preference'
        assert answer.evidence[0]['source_ref'] == 'confirm_policy_reading'
        if scope == 'first':
            save_intake(store, scope, 'confirm_policy_reading', 'No')
    profile, files, cfg = load_profile(store, 'first')
    answers, _ = draft_answers(store, 'first', form(field), JOB, profile, files, cfg)
    assert answers[field.id].value is None and answers[field.id].needs_review
    changed = {field.id: Answer(value='No', source='job_answer', needs_review=False).model_dump()}
    refresh_profile_answers(form(field), JOB, changed, lambda: (profile, ApplyProfile(), {}))
    assert changed[field.id]['value'] == 'No'


def test_policy_edits_invalidate_cached_reviews(tmp_path):
    store = Store(tmp_path)
    scope = 'local-candidate'
    Backlog(store, scope)
    field = question('Have you read the privacy notice?')
    store.put(scope, 'apply_card', 'finder-1', {
        'finder_id': 1, 'job': JOB, 'status': 'needs_you', 'version': 1, 'form': form(field).model_dump(),
        'answers': {field.id: Answer().model_dump()}, 'files': {}, 'hashes': {}, 'letter': ''})
    for index, (saved, expected) in enumerate([('Yes', 'Yes'), ('No', None), ('Yes', 'Yes')]):
        if index:
            save_intake(store, scope, 'confirm_policy_reading', saved)
        assert next(item for item in intake(store, scope)['answers']
                    if item['id'] == 'confirm_policy_reading')['value'] == saved
        card, = deck(store, scope)['cards']
        assert card['answers'][field.id]['value'] == expected
        assert field.id in card['review_question_ids']
        assert card['answers'][field.id]['needs_review']


def test_review_uses_standing_no_even_with_prior_employer_evidence(tmp_path):
    scope = 'local-candidate'
    store = Store(tmp_path)
    Backlog(store, scope)
    field = question('Have you ever worked for Northwind?', 'Yes', 'No')
    store.put(scope, 'apply_card', 'finder-1', {
        'finder_id': 1, 'job': JOB, 'status': 'needs_you', 'version': 1, 'form': form(field).model_dump(),
        'answers': {field.id: Answer().model_dump()}, 'files': {}, 'hashes': {}, 'letter': ''})
    card, = deck(store, scope)['cards']
    assert card['answers'][field.id]['value'] == '1'
    for company, expected in [('Coast', '1'), ('Northwind', '0')]:
        with store.db() as db:
            db.execute("""INSERT INTO profile_facts
                VALUES (?,?, 'experience',?,json_quote(?),'resume','fixture',?,1,'active',?,?)""",
                       (company, scope, f'experience.{company}.company', company, company, now(), now()))
        profile, files, cfg = load_profile(store, scope)
        draft, _ = draft_answers(store, scope, form(field), JOB, profile, files, cfg)
        card, = deck(store, scope)['cards']
        projected = card['answers'][field.id]
        assert draft[field.id].value == expected
        assert field.id in card['review_question_ids']
        assert projected['value'] == '1' and projected['needs_review']
        assert not card['missing']
        assert not answer_memory(store, scope)


@pytest.mark.parametrize('label', [
    'Would you need visa sponsorship?',
    'Will you need a visa sponsorship?',
    'Will you require sponsorship either now or in the future?',
    'Will you now or in the future require sponsorship for employment visa status (H-1B, J1, F1, OPT, etc.)?',
    'Will you require Northwind’s sponsorship to continue or extend your work authorization status?',
    'Do you now or will you in the future require sponsorship to work in the country you are applying to?',
    'Will you now or in the future require sponsorship for employment visa status (including transfers)?',
    'Do you now, or will you ever, require employment sponsorship to work in the country where this job is located?',
])
def test_sponsorship_preserves_polarity_and_country(label):
    from career_agent.deck_answers import resolve_screening_answer
    for needed in [True, False]:
        profile = dict(visa_sponsorship={'United States': needed})
        answer = resolve_screening_answer(question(label), JOB, {}, ats='ashby', country='United States', profile=profile)
        assert answer.value == ('Yes' if needed else 'No')
        assert not resolve_screening_answer(question(label), JOB, {}, ats='ashby', country='Japan', profile=profile)


def test_sponsorship_option_cannot_assert_permanent_residency():
    from career_agent.deck_answers import resolve_screening_answer
    profile = dict(visa_sponsorship={'United States': False})
    field = question('Do you require visa sponsorship?', 'No, I am a legal permanent resident', 'Yes')
    assert not resolve_screening_answer(field, JOB, {}, ats='ashby', country='United States', profile=profile)


@pytest.mark.parametrize('needed', [False, True])
def test_repeated_sponsorship_request_has_one_scope(needed):
    from career_agent.deck_answers import eligibility_key, resolve_screening_answer
    field = question('Sponsorship: Do you require sponsorship, or will you require sponsorship in the future '
                     'for employment authorization in the United States?', 'Select...', 'Yes', 'No')
    profile = dict(visa_sponsorship={'United States': needed})
    assert eligibility_key(field, 'Northwind', '') == 'visa_sponsorship:United States:both'
    answer = resolve_screening_answer(field, JOB, {}, ats='lever', country='', profile=profile)
    assert answer.value == ('1' if needed else '2')
    indirect = question('Will you now, or in the future, require sponsorship for employment visa status '
                        '(e.g. H-1B, TN visa status)?')
    assert eligibility_key(indirect, 'Northwind', 'United States') == 'visa_sponsorship:United States:both'
    assert not eligibility_key(indirect, 'Northwind', 'Japan')


@pytest.mark.parametrize('ai', [False, True])
@pytest.mark.parametrize('status,expected', [('us_citizen', '1'), ('us_permanent_resident', '0'), ('student_visa_opt', None)])
def test_only_confirmed_status_unlocks_precise_eligibility_choices(ai, status, expected):
    from career_agent.deck_answers import from_candidate_facts

    evidence = {'interview': {'work_authorization.status': status}}
    profile = dict(work_authorization={'United States': True}, visa_sponsorship={'United States': False})

    def answer(field):
        result = from_candidate_facts(field, JOB, profile, ApplyProfile(), evidence, {}, 'greenhouse', 'United States', ai=ai)
        return result.value if result else None

    assert answer(question('Citizenship Status', '(b) U.S. lawful permanent resident',
                           '(a) U.S. citizen or national of the United States')) == expected
    assert answer(question('Are you legally authorized to work in the United States?',
                           'I am authorized to work in the United States for any employer',
                           'I am authorized to work in the United States for my present employer only')) == (
                               '0' if expected else None)
    assert not answer(question('Citizenship Status', 'I am a U.S. citizen or permanent resident seeking W2 employment.'))
    assert not answer(question('Citizenship Status', 'US Citizen', description='Are you also a permanent resident of Canada?'))
    assert not answer(question('Are you authorized to work without restriction in Canada?'))
    countries = question('In what countries do you have the unrestricted right to work?').model_copy(update={'type': 'text'})
    result = from_candidate_facts(countries, JOB, profile, ApplyProfile(), evidence, {}, 'greenhouse', 'United States', ai=ai)
    if expected:
        assert result.value == 'United States' and result.needs_review
    else:
        assert not result or not result.value


def test_opaque_option_codes_and_old_proposals_cannot_supply_status():
    from career_agent.deck_answers import from_candidate_facts

    field = question('Will you require visa sponsorship or work authorization to work in the United States '
                     'now or at any point in the future?', 'No, I am a legal permanent resident', 'Yes')
    field.options[0].value = 'no'
    profile = dict(work_authorization={'United States': True}, visa_sponsorship={'United States': False})
    assert not from_candidate_facts(field, JOB, profile, ApplyProfile(), {}, {}, 'ashby', 'United States')
    evidence = {'interview': {'work_authorization.status': 'us_permanent_resident'}}
    result = from_candidate_facts(field, JOB, profile, ApplyProfile(), evidence, {}, 'ashby', 'United States')
    assert result.value == 'no' and result.source == 'profile.interview.work_authorization.status'

    status = question('What is your current right to work status?', 'US Citizen', 'Other')
    answers = {status.id: Answer(value='0', source='choice proposal', needs_review=True).model_dump()}
    refresh_profile_answers(form(status), JOB, answers, lambda: (profile, ApplyProfile(), {}))
    assert not answers[status.id]['value']


@pytest.mark.parametrize('country,locations', [('GB', ['London, United Kingdom']), ('', []), ('', ['US', 'Canada'])])
def test_us_visa_examples_cannot_establish_the_work_country(tmp_path, country, locations):
    store = Store(tmp_path)
    prompt = question('Will you now or in the future require sponsorship for employment visa status (e.g., H-1B, etc.)?',
                      'Yes', 'No')
    application = form(prompt).model_copy(update={'ats': 'lever', 'country': country, 'locations': locations})
    job = {**JOB, 'ats': 'lever', 'location': '; '.join(locations)}
    profile = dict(visa_sponsorship={'United States': False})
    answers, _ = draft_answers(store, 'local', application, job, profile, {}, ApplyProfile())
    assert not answers[prompt.id].value
    stale = Answer(value='1', source='profile.visa_sponsorship.United States.both', needs_review=False)
    stored = {prompt.id: stale.model_dump()}
    refresh_profile_answers(application, job, stored, lambda: (profile, ApplyProfile(), {}))
    assert not stored[prompt.id]['value']


def test_office_policy_can_describe_the_employers_accommodation_process():
    notice = ('We consider requests for accommodation and work with employees to explore reasonable '
              'accommodations. Please confirm you have read and understand the in-office policy.')
    assert policy_read_confirmation(question(notice)) == 'Yes'
    for extra in (' Do you require accommodations?', ' I can perform all essential functions.',
                  ' I consent to arbitration.', ' I meet the qualifications.'):
        assert policy_read_confirmation(question(notice + extra)) is None
    assert policy_read_confirmation(question(notice, 'Yes', 'I need an accommodation')) is None

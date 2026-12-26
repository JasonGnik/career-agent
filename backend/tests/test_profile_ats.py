"""Compare the same nine PR2 captures using a profile built entirely via intake."""
from collections import Counter
import hashlib
import json
import pytest
from pathlib import Path

from career_agent.ats_drafting import draft_evidence, draft_form
from career_agent.ats_locations import posting_country
from career_agent.ats_schema import ApplicationForm, FormField, Option
from career_agent.applications import get_application_profile
from career_agent.career_interview import next_questions
from career_agent.profile_facts import candidate_profile, import_document, record_answer, truthfulness_lookup
from career_agent.store import Store
from test_ats_forms import CASES, REQUIRED_ANSWERS, load_form

FIXTURES = Path(__file__).parent / 'fixtures' / 'profile'


def assert_supported(field, answer, resume, lookup, job_country):
    """Check the answer against the actual SQLite observations, including decoded option labels."""
    rows = answer.evidence
    assert rows, (field.label, answer)
    for row in rows:
        assert row in lookup[row['key']]
        assert row['source_ref'] and row['quote'] and row['source_kind'] in ('resume', 'linkedin', 'interview')
    facts = {r['key']: r['value'] for r in rows}
    if field.type == 'file':
        assert answer.value == 'resume' and answer.reason == resume['name']
        assert facts == {'document.resume.' + resume['id']: resume['name']}
        return

    # A form may submit an opaque ID. Its displayed label is the factual claim.
    choices = answer.value if isinstance(answer.value, list) else [answer.value]
    if field.options:
        options = {o.value: o.label for o in field.options}
        choices = [options[value] for value in choices]
    src = answer.source.removeprefix('profile.')
    if src == 'full_name':
        assert choices == [facts['identity.first_name'] + ' ' + facts['identity.last_name']]
    elif src == 'city_state':
        assert facts['identity.country'] == 'United States'
        assert choices == [facts['identity.city'] + ', ' + facts['identity.state']]
    elif src in ('current_title', 'current_company', 'recent_company'):
        part = 'title' if src == 'current_title' else 'company'
        role_key, = [k.removesuffix('.' + part) for k in facts if k.endswith('.' + part)]
        assert facts[role_key + '.end'] == 'Present' and choices == [facts[role_key + '.' + part]]
    elif src.startswith('eeo.'):
        assert facts == {'application.' + src: 'Decline to answer'} and answer.needs_review
        assert choices[0].casefold() in {
            'decline to self identify', 'decline to self-identify', 'prefer not to disclose',
            'choose not to disclose', 'i prefer not to answer', 'i decline to self-identify for protected veteran status',
            "i don't wish to answer", 'i do not want to answer',
        }
    elif src in ('country', 'work_countries'):
        # Verify displayed labels independently of the drafter's option matcher.
        countries = ['United States' if c in ('US', 'USA', 'United States of America') else c for c in choices]
        assert countries == ([facts['identity.country']] if src == 'country' else facts['application.work_countries'])
    elif src == 'has_restrictive_agreement':
        assert facts == {'application.has_restrictive_agreement': False} and choices == ['No']
    elif src.startswith(('work_authorization.', 'visa_sponsorship.')):
        assert choices == ['Yes' if facts['application.' + src] else 'No']
        if 'selected in' in field.label:
            assert facts['application.work_countries'] == [src.split('.', 1)[1]]
        else:
            assert src.split('.', 1)[1] == job_country
    else:
        key = 'criteria.start_date' if src == 'start_date' else 'identity.' + src
        assert choices == [facts[key]]


def test_ats_coverage_with_imported_profile_and_interview(tmp_path):
    store, scope = Store(tmp_path), 'synthetic-profile'
    for kind in ('resume', 'linkedin'):
        file = FIXTURES / (kind + '.pdf')
        doc = import_document(store, scope, file.read_bytes(), file.name, kind)
        if kind == 'resume':
            resume = store.get(scope, 'document', doc['id'])
            assert resume['original_file']['sha256'] == hashlib.sha256(file.read_bytes()).hexdigest()
    for entry in json.loads((FIXTURES / 'interview.json').read_text()):
        row = record_answer(store, scope, **entry)
        assert row['quote'] == entry['answer'] and row['value'] is not None
    # Use the same projection that freezes inputs for application preparation.
    profile = get_application_profile(store, scope)
    facts = candidate_profile(store, scope)['facts']
    assert not next_questions(facts)
    evidence = draft_evidence(facts, profile, resume_id=resume['id'])
    lookup = {k: truthfulness_lookup(store, scope, k) for k in {f['key'] for f in facts}}
    baseline, answered, required = Counter(), Counter(), Counter()
    for path in CASES:
        _, _, form = load_form(path)
        country = posting_country(form)
        draft = draft_form(form, profile, {'resume': resume['name']}, job={'country': country}, fact_evidence=evidence)
        before, count = REQUIRED_ANSWERS[form.board]
        assert count == draft.required_fields
        baseline[form.ats] += before
        answered[form.ats] += draft.answered_required
        required[form.ats] += count
        for field in form.fields:
            answer = draft.answers[field.id]
            if answer.value is not None:
                assert_supported(field, answer, resume, lookup, country)
            elif field.type != 'hidden':
                assert answer.needs_review and answer.reason
    for ats in required:
        print(f'{ats}: {baseline[ats]}/{required[ats]} -> {answered[ats]}/{required[ats]}')
    print(f'Total: {baseline.total()}/{required.total()} -> {answered.total()}/{required.total()}')
    # The partial profile now supplies scoped eligibility on both Reddit and Stripe.
    assert dict(baseline) == {'ashby': 15, 'greenhouse': 19, 'lever': 14}
    assert dict(required) == {'ashby': 26, 'greenhouse': 44, 'lever': 26}
    assert dict(answered) == {'ashby': 19, 'greenhouse': 27, 'lever': 14}
    assert (answered.total(), required.total()) == (60, 96)


def single_field(label, kind='text', *, options=(), survey=False):
    field = FormField(id='response', name='response', label=label, type=kind, raw_type=kind, required=True,
                      survey=survey, options=[Option(value=str(i), label=s) for i, s in enumerate(options)])
    return ApplicationForm(ats='ashby', board='synthetic', job_id='test', title='Test', apply_url='', source_url='',
                           fields=[field])


def test_standard_answers_require_the_right_fact_and_units():
    salary = {'amount': 150000, 'currency': 'USD'}
    profile = {'salary_expectation': salary, 'notice_period': 'Four weeks'}
    def answer(label, kind='text', facts=profile):
        return draft_form(single_field(label, kind), facts, {}).answers['response']
    assert answer('Salary expectation').value == '150000 USD'
    assert answer('Expected annual base salary (USD)', 'number').value == '150000'
    assert answer('Salary expectation', facts={'salary_floor': salary}).value is None
    assert answer('Salary expectation in EUR', 'number').value is None
    assert answer('Salary expectation', 'number').value is None
    assert answer('What is your current salary?').value is None
    assert answer('What is your notice period?').value == 'Four weeks'


@pytest.mark.parametrize(('instruction', 'kind', 'expected'), [
    ('Kindly indicate your salary expectation in USD for full year base salary', 'text', '150000'),
    ('Kindly indicate your salary expectation in CAD for full year base salary', 'text', None),
    ('Please indicate your hourly rate in USD', 'text', None),
    ('Include total compensation in USD.', 'text', None),
    ('Enter your previous base salary in USD.', 'text', None),
    ('Enter an amount without commas.', 'text', '150000 USD'),
    ('Enter an amount without commas.', 'number', None),
])
def test_salary_expectation_respects_employer_instructions(instruction, kind, expected):
    form = single_field('Salary expectation', kind)
    form.fields[0].description = f'<p>{instruction}</p>'
    draft = draft_form(form, {'salary_expectation': {'amount': 150000, 'currency': 'USD'}}, {})
    assert draft.answers['response'].value == expected


def test_relative_eligibility_requires_an_answered_country_selection():
    _, _, form = load_form(next(f for f in CASES if f.stem.startswith('stripe-')))
    selection, auth, sponsor = [f for f in form.fields if 'countries you anticipate' in f.label
                               or 'location(s) you selected' in f.label]
    profile = {'work_countries': ['United States'], 'work_authorization': {'US': True},
               'visa_sponsorship': {'US': False}}
    def responses(fields, facts=profile):
        return draft_form(form.model_copy(update={'fields': fields}), facts, {}).answers
    answers = responses([selection, auth, sponsor])
    assert [answers[f.id].source for f in [auth, sponsor]] == [
        'profile.work_authorization.US', 'profile.visa_sponsorship.US']
    assert responses([auth])[auth.id].value is None
    assert responses([selection, form.fields[0], auth])[auth.id].value is None
    unknown_option = {**profile, 'work_countries': ['Fictional Country']}
    assert responses([selection, auth], unknown_option)[auth.id].value is None
    ambiguous = {**profile, 'work_countries': ['United States', 'Australia']}
    assert responses([selection, auth], ambiguous)[auth.id].value is None


def test_survey_answer_needs_an_exact_topic_and_an_offered_choice():
    def answer(label, options, choice):
        form = single_field(label, 'single_select', options=options, survey=True)
        return draft_form(form, {'eeo': {'gender': choice}}, {}).answers['response']
    assert answer('Gender', ['Female', 'Male'], 'Female').value == '0'
    assert answer('Gender', ['Female', 'Male'], '0').value is None
    assert answer('Gender', ['Male', 'Female'], 'Decline to answer').value is None
    assert answer('Gender', ['Prefer not to say', 'Prefer not to disclose'], 'Decline to answer').value is None
    assert answer('Pronouns', ['Prefer not to say'], 'Decline to answer').value is None
    assert answer('Disability status', ['Prefer not to say'], 'Decline to answer').value is None
    free_text = draft_form(single_field('Gender', survey=True), {}, {}, job_answers={'Gender': 'Male'})
    assert free_text.answers['response'].value is None and free_text.answers['response'].needs_review


def test_generic_input_name_does_not_override_reference_question():
    form = single_field('What is your reference’s email address?')
    form.fields[0].name = 'email'
    answer = draft_form(form, {'email': 'candidate@example.test'}, {}).answers['response']
    assert answer.value is None and answer.needs_review


@pytest.mark.parametrize(('board', 'label', 'key'), [
    ('openai', 'Are you authorized to work in the country where the job is located?', 'work_authorization'),
    ('openai', 'Will you now or in the future require sponsorship for employment visa status in this country?', 'visa_sponsorship'),
    ('reddit', 'Do you now, or will you in the future, require immigration sponsorship to work at Reddit?', 'visa_sponsorship'),
    ('notion', 'Will you now or in the future require Notion to sponsor an immigration case in order to employ you?', 'visa_sponsorship'),
    ('ashby', 'Will you now or in the future require sponsorship for employment visa status to work in this location?', 'visa_sponsorship'),
    ('airbnb', 'Will you now or in the future require company sponsorship to retain or extend your work authorization in the country where the job is located?', 'visa_sponsorship'),
])
def test_relative_eligibility_is_specific_to_posting_country(board, label, key):
    form = single_field(label, 'boolean').model_copy(update={'board': board})
    profile = {key: {'US': True, 'Netherlands': False}, 'country': 'United States',
               'work_countries': ['United States'], 'answers': {label: 'Yes'}}
    def answer(country):
        return draft_form(form, profile, {}, job={'country': country, 'location': 'United States'}).answers['response']
    assert answer('Netherlands').value == 'No'
    assert answer('USA').source == 'profile.' + key + '.US'
    assert answer('Spain').value is None
    assert answer('').value is None and answer('').needs_review


def test_employer_specific_sponsorship_requires_matching_employer_and_single_issue():
    profile = {'visa_sponsorship': {'US': False}}
    for label in ('Do you now, or will you in the future, require immigration sponsorship to work at Another Company?',
                  'Will you now or in the future require Notion to sponsor an immigration case in order to employ you or your family?'):
        form = single_field(label, 'boolean')
        answer = draft_form(form, profile, {}, job={'company': 'Notion', 'country': 'United States'}).answers['response']
        assert answer.value is None and answer.needs_review


@pytest.mark.parametrize('label,region', [
    ('Are you legally authorized to reside and work in the United States?', 'United States'),
    ('Are you authorized to work in the United States now and in the future?', 'United States'),
    ('Will you now or in the future require sponsorship for US employment authorization in Canada?', 'United States'),
    ('Will you now or in the future require sponsorship for US employment authorization in this country?', 'Canada'),
])
def test_eligibility_with_additional_conditions_stays_open(label, region):
    form = single_field(label, 'boolean')
    profile = {'work_authorization': {'US': True}, 'visa_sponsorship': {'US': False, 'Canada': False}}
    answer = draft_form(form, profile, {}, job={'country': region}).answers['response']
    assert answer.value is None and answer.needs_review


@pytest.mark.parametrize('label', ['US', 'USA', 'U.S.', 'United States', 'United States of America'])
def test_evidenced_residence_matches_one_offered_country_alias(label):
    form = single_field('Please select the country where you currently reside.', 'single_select',
                        options=['United States Minor Outlying Islands', label])
    profile = {'country': 'United States', 'work_countries': ['Canada']}
    evidence = {'profile.country': [{'key': 'identity.country', 'value': 'United States'}]}
    answer = draft_form(form, profile, {}, fact_evidence=evidence).answers['response']
    assert answer.value == '1' and answer.evidence == evidence['profile.country']
    form.fields[0].options.append(Option(value='duplicate', label='United States'))
    answer = draft_form(form, profile, {}, fact_evidence=evidence).answers['response']
    assert answer.value is None and answer.needs_review


def test_ambiguous_capture_never_borrows_intended_country_for_sponsorship():
    _, _, form = load_form(next(p for p in CASES if p.name.startswith('Ashby-')))
    question = next(field for field in form.fields if 'require sponsorship' in field.label)
    profile = {'work_countries': ['United States'], 'visa_sponsorship': {'US': False, 'Spain': True}}
    country = posting_country(form)
    answer = draft_form(form, profile, {}, job={'country': country}).answers[question.id]
    assert not country and answer.value is None and answer.needs_review


def test_spain_facts_match_full_option_text_without_inventing_sponsorship_timing():
    _, _, form = load_form(next(p for p in CASES if p.name.startswith('airbnb-')))
    auth = next(f for f in form.fields if 'legally authorized' in f.label)
    sponsor = next(f for f in form.fields if 'company sponsorship' in f.label)
    job = {'country': posting_country(form)}
    profile = {'work_authorization': {'Spain': True}, 'visa_sponsorship': {'Spain': False}}
    answers = draft_form(form, profile, {}, job=job).answers
    assert answers[auth.id].value == auth.options[0].value
    assert answers[sponsor.id].value == sponsor.options[-1].value
    profile['visa_sponsorship']['Spain'] = True
    ambiguous = draft_form(form, profile, {}, job=job).answers[sponsor.id]
    assert ambiguous.value is None and ambiguous.needs_review


def test_salary_and_notice_require_both_saved_facts():
    target = {'amount': 125000, 'currency': 'USD'}
    profile = dict(salary_expectation=target, notice_period='two weeks')

    def answer(label, facts=profile, kind='text'):
        return draft_form(single_field(label, kind), facts, {}).answers['response'].value

    combined = 'What are your salary expectations and notice period?'
    assert answer(combined) == '125000 USD. My notice period is two weeks.'
    assert answer('What are your salary expectations for this position?') == '125000 USD'
    assert not answer(combined, dict(salary_expectation=target))
    assert not answer(combined, kind='number')
    assert not answer('Expected salary in GBP and notice period')
    assert not answer('Current salary and notice period')

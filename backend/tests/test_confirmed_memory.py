import pytest

from career_agent.applications import save_application_profile
from career_agent.apply_deck import deck
from career_agent.ats_drafting import Answer, draft_form
from career_agent.ats_schema import ApplicationForm, FormField, Option
from career_agent.deck_answers import draft_answers, load_profile
from career_agent.finder.backlog import Backlog
from career_agent.store import Store


JOB = {'company': 'Cedar Loop'}


def form_for(question, options=()):
    kind = 'single_select' if options else 'text'
    field = FormField(id='q', name='q', label=question, type=kind, raw_type=kind, required=True,
                      options=[Option(value=str(i), label=label) for i, label in enumerate(options)])
    return ApplicationForm(ats='greenhouse', board='cedar', job_id='1', title='Engineer',
                           apply_url='https://job-boards.greenhouse.io/cedar/jobs/1', source_url='', fields=[field])


def draft(question, answers, options=()):
    return draft_form(form_for(question, options), {'answers': answers}, {}, job=JOB).answers['q']


def test_saved_card_refresh(tmp_path, monkeypatch):
    store = Store(tmp_path)
    Backlog(store, 'scope')
    form = form_for('Full Legal Name')
    job = dict(**JOB, title='Engineer', location='Chicago', ats='greenhouse', url=form.apply_url)
    (tmp_path / 'apply-profile.json').write_text('{"answers":{"Middle name":"May"}}')
    for i, (source, prior) in enumerate([('profile.full_name', 'Alex Lin'), ('job_answer', 'A. Lin')], 1):
        answer = Answer(value=prior, source=source, needs_review=False)
        card = dict(finder_id=i, status='ready', version=1, job=job, offline=True,
                    form=form.model_dump(), answers={'q': answer.model_dump()}, files={}, hashes={}, letter='')
        store.put('scope', 'apply_card', f'finder-{i}', card)

    def read():
        return {c['finder_id']: c['answers']['q'] for c in deck(store, 'scope')['cards']}

    assert read()[1]['value'] == 'Alex Lin'
    save_application_profile(store, 'scope', dict(first_name='Alex', last_name='Lin',
                             answers={'Full legal name': 'Alex May Lin'}))
    # Cache an old review against the same card and profile as the new reader.
    with monkeypatch.context() as old:
        old.setattr('career_agent.deck_answers.CONFIRMED_MEMORY_VERSION', 1)
        old.setattr('career_agent.deck_answers.memory_question', lambda field, answers: None)
        assert read()[1]['value'] == 'Alex Lin'
    refreshed = read()
    assert refreshed[1]['value'] == 'Alex May Lin'
    assert refreshed[1]['evidence'][0]['key'] == 'application.answers.Full legal name'
    assert refreshed[2]['value'] == 'A. Lin'
    assert read() == refreshed


def test_new_card_uses_confirmed_education_answer(tmp_path):
    store = Store(tmp_path)
    save_application_profile(store, 'scope', {'answers': {'Highest degree earned': 'Masters'}})
    form = form_for('What is your highest completed degree?', ['Bachelors', 'Masters'])
    form.fields[0].section = 'Education'
    profile, files, cfg = load_profile(store, 'scope')
    answers, _ = draft_answers(store, 'scope', form, JOB, profile, files, cfg)
    assert answers['q'].value == '1'
    assert answers['q'].needs_review is False


@pytest.mark.parametrize('original,question,values', [
    ('Full legal name', 'Please enter your complete legal name', ('Jo Kim', 'Sam A Diaz')),
    ('Middle name', 'What is your middle name?', ('Lee', 'Drew')),
    ('Preferred name', 'What name do you go by?', ('Jo', 'Sam')),
    ('Notice period', 'How much notice do you need to give your current employer?', ('3 weeks', '10 days')),
    ('Offer deadline', 'When is your offer deadline?', ('May 3', 'June 9')),
    ('GRE score', 'What was your GRE score?', ('302', '316')),
    ('LinkedIn URL', 'Please share a link to your LinkedIn profile', ('linkedin.com/in/a', 'linkedin.com/in/b')),
    ('Highest level of education', 'What is the highest level of education you have completed?', ('BA', 'MS')),
])
def test_confirmed_text(original, question, values):
    for value in values:
        assert draft(question, {original: value}).value == value
        assert draft(original, {original: value}).value == value
    assert draft(question, {}).value is None


@pytest.mark.parametrize('original,question', [
    ('Are you willing to relocate?', 'Would you be open to relocation?'),
    ('Can you work on-site in Boston?', 'Are you able to work onsite in Boston?'),
    ('Can you work onsite three days per week?', 'Are you available to work on-site 3 days a week?'),
    ('Are you currently a full-time student?', 'Are you enrolled in full time education?'),
    ('Do you have any offer deadlines?', 'Are you facing any competing offer deadlines?'),
    ('Do you have any other offers?', 'Do you currently have other job offers?'),
    ("Do you have a valid driver's license?", 'Do you hold a valid driving licence?'),
    ('Do you own a car?', 'Are you a car owner?'),
    ('Have you taken the GRE?', 'Have you sat for the GRE?'),
    ('Do you require reasonable adjustments for the interview?',
     'Do you need reasonable accommodations for the interview process?'),
])
def test_confirmed_select(original, question):
    for value, expected in [('Yes', '1'), ('No', '0')]:
        assert draft(question, {original: value}, ['No', 'Yes']).value == expected
        assert draft(question, {original: value}, ['Maybe']).value is None


@pytest.mark.parametrize('original,question', [
    ('Full legal name', 'Full name'), ('Middle name', 'Middle initial'),
    ('Preferred name', 'Preferred last name'), ('Notice period', 'Earliest start date'),
    ('Are you open to relocation?', 'Are you not open to relocation?'),
    ('Can you work onsite in Boston?', 'Can you work onsite in Chicago?'),
    ('Can you work onsite three days a week?', 'Can you work onsite two days per week?'),
    ('Notice period in weeks', 'Notice period in months'),
    ('Do you need relocation assistance?', 'Are you willing to relocate?'),
    ('Do you have a car?', 'Do you own a car?'),
    ('Are you legally authorized to work in the United States?',
     'Are you legally eligible for employment in the United States?'),
    ('Can you work onsite?', 'Can you work onsite next year?'),
    ('Do you own a car?', 'Do you have access to a car?'),
    ('Do you have any offers?', 'Do you have any offer deadlines?'),
    ('GRE score', 'GRE verbal score'), ('LinkedIn profile', "Your reference’s LinkedIn profile"),
    ('Highest degree', 'Highest degree in progress'),
    ('Do you need interview adjustments?', 'Do you need workplace adjustments?'),
    ('Do you drive?', 'Do you drive and own a car?'),
    ('Can you relocate?', 'Can you relocate for a sales role?'),
    ('Can you relocate?', 'Could you possibly relocate?'),
    ('Can you work onsite?', 'Are you willing to work onsite?'),
    ('Are you willing to relocate?', 'Are you willing to relocate to Boston?'),
    ('Can you work onsite but not remotely?', 'Can you work remotely but not onsite?'),
    ('Do you have a valid driving licence?', 'Can you drive?'),
    ('Do you have access to a car?', 'Do you have reliable transportation?'),
    ('What is your gender?', 'Gender identity'),
    ('Salary expectation', 'Expected pay'), ('Current employer', 'Most recent company'),
    ('Do you need sponsorship?', 'Will you need sponsorship?'),
    ('Did you work for Acme?', 'Did you work for Cedar Loop?'),
])
def test_no_transfer(original, question):
    for source, target in [(original, question), (question, original)]:
        assert draft(target, {source: 'Yes'}).value is None


def test_conflicts_block_even_exact_matches():
    answers = {'Middle name': 'Lee', 'Your middle name': 'May'}
    assert draft('What is your middle name?', answers).value is None
    assert draft('Middle name', answers).value is None


@pytest.mark.parametrize('labels,values', [
    (('Legal name (full)', 'What is your full legal name as shown on your ID?',
      'Full legal name (including middle name)'), ('Alex May Lin', 'Sam Jo Reed')),
    (('Middle name (if any)', 'Legal middle name, if applicable', 'Middle legal name'), ('May', 'Jo')),
    (('Preferred name', 'What do you like to be called?', 'Name you prefer to go by'), ('Al', 'Sam')),
    (('Notice period', 'Length of notice required', 'How much notice would you need to provide to your employer?'),
     ('A month', '14 days')),
    (('Notice period (weeks)', 'How many weeks of notice must you give?', 'Notice period in weeks'), ('2', '6')),
    (('Offer deadline', 'When does your job offer expire?', 'Deadline for your competing offer'), ('May 5', 'July 1')),
    (('GRE score', 'What score did you get on the GRE?', 'Your score on the GRE exam'), ('304', '325')),
    (('LinkedIn', 'URL of your LinkedIn profile', 'LinkedIn profile (URL)'), ('https://linkedin.com/in/a', 'https://linkedin.com/in/b')),
    (('Highest education level', 'Highest level of education completed', 'What is your highest completed education level?'),
     ('High school', 'College')),
    (('Highest degree', 'What is the highest degree you hold?', 'Highest degree awarded'), ('BA', 'PhD')),
])
def test_text_requests_in_both_directions(labels, values):
    for original, question in zip(labels, labels[1:] + labels[:1]):
        for value in values:
            wrapped = f'Could you please provide your {labels[0]}?'
            for source, target in [(original, question), (question, original), (wrapped, question)]:
                assert draft(target, {source: value}).value == value


@pytest.mark.parametrize('labels', [
    ('Willingness to relocate', 'Would you be willing to move?', 'Open to relocation?'),
    ('Can you work onsite?', 'On-site availability', 'Are you available for in-office work?'),
    ('Can you work on-site in Boston two days each week?', 'Can you work in our Boston office 2 days per week?',
     'Are you able to work onsite two days a week in Boston?'),
    ('Do you have any offers?', 'Any outstanding job offers?', 'Are there any other offers on the table?'),
    ('Do you have any competing offer deadlines?', 'Any upcoming offer deadlines?', 'Are you facing an offer deadline?'),
    ('Can you drive?', 'Are you able to drive a car?', 'Driving ability'),
    ('Do you own a car?', 'Car ownership', 'Do you have your own car?'),
    ('Do you have access to a car?', 'Access to a car', 'Is a car available to you?'),
    ("Valid driver's license", 'Do you hold a valid driving licence?', 'Do you currently possess a valid driver license?'),
    ('Have you taken the GRE?', 'Did you sit for the GRE exam?', 'Have you ever taken the GRE test?'),
    ('Are you in full-time education?', 'Are you studying full time?', 'Are you currently a full-time student?'),
    ('Do you need any interview accommodations?', 'Are any reasonable adjustments required for interviews?',
     'Will you require an accommodation during the interview process?'),
    ('Do you need adjustments during recruitment?', 'Will you require any accommodations for the hiring process?',
     'Are reasonable adjustments needed during the recruitment process?'),
])
def test_select_requests_in_both_directions(labels):
    for original, question in zip(labels, labels[1:] + labels[:1]):
        for source, target in [(original, question), (question, original)]:
            for value, expected in [('Yes', '1'), ('No', '0')]:
                assert draft(target, {source: value}, ['No', 'Yes']).value == expected
                assert draft('Please confirm: ' + target, {source: value}, ['No', 'Yes']).value == expected
            assert draft(target, {}, ['No', 'Yes']).value is None


@pytest.mark.parametrize('other', [
    'Can you work onsite in Boston next summer?', 'Can you work onsite in Boston and relocate?',
    'Can you work onsite in Boston for Cedar Loop?', 'Can you work onsite in Boston for this role?',
    'Can your spouse work onsite in Boston?', 'Are you possibly able to work onsite in Boston?',
    'Can you work onsite in Boston without accommodations?', 'Are you unable to work onsite in Boston?',
])
def test_qualified_site_questions(other):
    plain = 'Are you able to work on-site in Boston?'
    for source, target in [(plain, other), (other, plain)]:
        assert draft(target, {source: 'Yes'}, ['Yes', 'No']).value is None


@pytest.mark.parametrize('source,target', [
    ('What was your full legal name?', 'Full legal name'),
    ('What was your notice period?', 'Notice period'),
    ('Have you ever received a job offer?', 'Do you have any pending offers?'),
    ('Would you need an accommodation for this role?', 'Do you need interview adjustments?'),
    ('If you can drive', 'Can you drive?'),
    ('Do you need any accommodations?', 'Do you require any adjustments for recruitment?'),
    ('Highest degree earned', 'Highest education level'),
    ('Are you enrolled in a degree program?', 'Are you enrolled in a full-time degree program?'),
    ('Do you own a car?', 'Do you own a vehicle?'),
    ('Do you have a driving licence?', 'Do you hold a valid driving licence?'),
    ('LinkedIn profile URL', 'Company LinkedIn URL'),
    ('GRE score', 'What was your most recent GRE score?'),
])
def test_no_scope_changes(source, target):
    assert draft(target, {source: 'Yes'}).value is None
    assert draft(source, {target: 'Yes'}).value is None


def test_known_us_posting_keeps_curated_authorization():
    key = 'Are you legally authorized to work in the United States?'
    form = form_for('Are you legally eligible for employment in the United States?', ['No', 'Yes'])
    for country, expected in [('United States', '1'), ('Canada', None)]:
        answer = draft_form(form, {'answers': {key: 'Yes'}}, {}, job=dict(JOB, country=country)).answers['q']
        assert answer.value == expected


def test_saved_text_retains_formatting():
    value = '  Jo A.  Doe '
    assert draft('Legal full name', {'Full legal name': value}).value == value


@pytest.mark.parametrize('source,target', [
    ('Please tell us if you have ever taken the Graduate Record Examination (GRE).', 'Have you taken the GRE?'),
    ('Please confirm whether you are willing to relocate to Denver.', 'Open to relocation to Denver?'),
    ('Please indicate if you currently have a car.', 'Do you have a car?'),
    ('Please let us know whether you need any interview accommodations.', 'Do you require adjustments for interviews?'),
    ('In Boston, can you work on-site three days each week?', 'Are you able to work onsite in Boston 3 days a week?'),
])
def test_indirect_requests(source, target):
    assert draft(target, {source: 'No'}).value == 'No'
    assert draft(source, {target: 'Yes'}).value == 'Yes'


def test_corrections_reach_pending_and_future_answers_in_one_scope(tmp_path):
    from career_agent.apply_deck import review_profile
    from career_agent.deck_answers import refresh_profile_answers
    from career_agent.profile_facts import candidate_profile, edit_fact, profile_facts

    store = Store(tmp_path)
    original = 'What name do you go by?'
    for scope, name in [('one', 'Rae'), ('two', 'Kai')]:
        save_application_profile(store, scope, {'answers': {original: name}})
    form = form_for('Preferred name')
    pending = {'q': Answer().model_dump()}

    def refresh(scope):
        refresh_profile_answers(form, JOB, pending, lambda: review_profile(store, scope))
        return pending['q']

    assert refresh('one')['value'] == 'Rae'
    first, = profile_facts(store, 'one')
    edited = edit_fact(store, 'one', first['id'], 'Sam')
    assert refresh('one')['value'] == 'Sam'
    assert pending['q']['evidence'][0]['id'] == edited['id']
    profile, files, cfg = load_profile(store, 'one')
    assert draft_answers(store, 'one', form, JOB, profile, files, cfg)[0]['q'].value == 'Sam'
    assert refresh('two')['value'] == 'Kai'
    assert refresh('one')['value'] == 'Sam'
    save_application_profile(store, 'one', {'answers': {original: 'Sam', 'Preferred name': 'Kim'}})
    assert refresh('one')['value'] is None
    assert 'disagree' in pending['q']['reason']
    assert candidate_profile(store, 'one')['conflicts']
    correction = edit_fact(store, 'one', edited['id'], 'Jo')
    assert refresh('one')['value'] == 'Jo'
    assert not candidate_profile(store, 'one')['conflicts']
    assert [r['value'] for r in profile_facts(store, 'one') if r['status'] == 'superseded'] == ['Rae', 'Sam', 'Kim']
    edit_fact(store, 'one', correction['id'])
    assert refresh('one')['value'] is None
    assert refresh('two')['value'] == 'Kai'


def test_reference_section_and_field_id_do_not_authorize_reuse():
    form = form_for('Email')
    form.fields[0].section = 'References'
    profile = {'answers': {'Email': 'self@example.org', 'q': 'another@example.org'}}
    assert draft_form(form, profile, {}, job=JOB).answers['q'].value is None
    assert draft('Name your favorite color', {'q': 'Not a color'}).value is None


@pytest.mark.parametrize('saved,question', [
    ('Do you currently have any outstanding job offers?', 'Do you have a job offer from our company?'),
    ('Do you have any offers?', 'Do you have an offer pending from us?'),
    ('Do you require interview accommodations?', 'Can you provide required interview accommodations?'),
    ('Preferred name', 'Do you have a nickname?'),
    ('LinkedIn URL', 'Do you have a public LinkedIn profile?'),
    ('Notice period', 'How much notice do we need to give?'),
])
def test_actor_and_answer_type_are_not_interchangeable(saved, question):
    assert draft(question, {saved: 'Yes'}).value is None


def test_conflicting_contact_details_and_non_candidate_sections():
    profile = {'answers': {'Email address': 'old@example.org'}, 'email': 'new@example.org'}
    form = form_for('Email')
    assert draft_form(form, profile, {}).answers['q'].source == 'memory conflict'
    form.fields[0].section = 'Previous employer'
    assert draft_form(form, profile, {}).answers['q'].value is None


@pytest.mark.parametrize('section', ['Emergency contacts', 'Previous employment', 'Recommender',
                                      'Professional referees', 'Employment verification', 'Recruiter Information'])
def test_contact_memory_requires_applicant_context(section):
    form = form_for('Email')
    form.fields[0].section = section
    assert draft_form(form, {'answers': {'Email address': 'self@example.org'}}, {}).answers['q'].value is None


@pytest.mark.parametrize('label,answers,structured', [
    ('Full name', {'Name in full': 'Old Name'}, {'first_name': 'New', 'last_name': 'Name'}),
    ('Mobile number', {'Cell phone number': '111'}, {'phone': '222'}),
])
def test_changed_structured_contacts_require_review(label, answers, structured):
    answer = draft_form(form_for(label), {'answers': answers, **structured}, {}).answers['q']
    assert answer.value is None and answer.source == 'memory conflict'

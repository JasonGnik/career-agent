"""Synthetic Greenhouse fields. Each row rotates the saved wording and the new prompt."""
import pytest

from career_agent.ats_drafting import draft_form
from career_agent.ats_schema import ApplicationForm, FormField, Option


TEXT = [
    ('Jo Ann Li', 'Ali Lee', 'Full legal name|Legal name in full|Enter your full name as it appears on your government-issued ID|Applicant’s complete legal name|What is your legal name (first, middle and last)?|Full legal name including your middle name'),
    ('Lee', 'Jo', 'Middle name|Middle name(s)|Applicant middle name|What’s your legal middle name, if any?|Kindly type your middle name here|Middle name (if applicable)'),
    ('Al', 'Jo', 'Preferred name|What would you like to be called?|Which name do you go by?|Name you’d like us to use|How should we address you?|By what name do you prefer to be called?'),
    ('2 weeks', '30 days', 'Notice period|How long is your notice period?|What length of notice is required by your employer?|How much notice must you give your employer?|Notice period required by current employer|If applicable, what is your current notice period?'),
    ('3', '4', 'Notice period in weeks|Weeks of notice required|How many weeks’ notice do you have to give?|Required notice (weeks)|How long is your notice period in weeks?|Notice period - weeks'),
    ('June 2', 'May 9', 'Offer deadline|When must you respond to your job offer?|Offer expiration date|By what date do you need to accept or decline your offer?|When is your other offer due?|Date your competing offer expires'),
    ('301', '322', 'GRE score|How did you score on the GRE?|What score did you achieve on your GRE?|Score received on the Graduate Record Examination|Please report your total GRE score|What was your overall GRE test score?'),
    ('linkedin.com/in/ali', 'linkedin.com/in/kai', 'LinkedIn|Add your LinkedIn URL|Paste the link to your LinkedIn profile here|What is the web address for your LinkedIn page?|Link to LinkedIn|Could you share your LinkedIn profile link with us?'),
    ('High school', 'College', 'Highest level of education|What level of education have you completed at the highest level?|Highest educational level attained|What is the highest level of education that you’ve completed?|Highest education completed|Which is your highest level of education?'),
    ('BA', 'MS', 'Highest degree|What is the highest degree you have earned?|Highest degree conferred|Which degree is the highest you hold?|Highest academic degree obtained|What’s the highest degree awarded to you?'),
    ('2', '5', 'How many days per week can you work onsite?|Days available onsite per week|How many days a week are you able to come into the office?|Number of days available to work on-site each week'),
]

BINARY = [
    'Are you willing to relocate?|Would you consider moving?|Relocation willingness|Open to relocating?|Is relocation something you would consider?|Please indicate whether you are open to a move.',
    'Can you relocate?|Able to relocate?|Is relocation possible for you?|Are you able to move?|Ability to relocate',
    'Do you require relocation assistance?|Relocation support needed?|Will you need help moving?|Is assistance with relocation required?|Would you need support to relocate?',
    'Can you work onsite?|Available to work on site?|Is the applicant able to work in person?|Could you work from the office?|Availability for on-site work|Can you come into our office?',
    'Can you work in our Boston office three days a week?|Are you able to be on-site in Boston 3 days/week?|Boston office availability (three days per week)|Could you work from the Boston office 3 days weekly?|In Boston, are you available to work in person three days each week?',
    'Are you willing to work on site?|Open to working from the office?|Would you consider working in person?|Willingness to work onsite|Would you be open to in-office work?',
    'Do you have any other offers?|Any job offers outstanding?|Are there other offers currently on the table?|Are you holding any competing offers?|Do you currently have an offer in hand?|Other active job offers?',
    'Do you have any offer deadlines?|Are there any deadlines on your other offers?|Any pending offer deadlines?|Are you working against a competing offer deadline?|Do any of your offers have deadlines?|Are you facing deadlines for other job offers?',
    'Do you hold a valid driving licence?|Is your driver’s license valid?|Valid drivers license?|Do you possess a valid driver licence?|Are you the holder of a valid driving license?|Have you got a valid driving licence?',
    'Can you drive?|Able to drive a car?|Do you know how to drive?|Driving ability|Please confirm that you can drive.',
    'Do you own a car?|Car owner?|Is a car owned by you?|Do you have a car of your own?|Are you the owner of a car?|Car ownership',
    'Do you have access to a car?|Car access?|Is a car available for you to use?|Can you access a car?|Do you have a car available to you?|Access to a car',
    'Have you taken the GRE?|Did you sit the GRE?|Have you ever written the GRE exam?|GRE taken?|Has the applicant completed the Graduate Record Exam?|Please confirm whether you’ve taken the GRE.',
    'Are you a full-time student?|Currently studying full time?|Are you enrolled as a full-time student?|Is the applicant in full time education?|Full-time student status|Do you study full-time?',
    'Do you need interview accommodations?|Are any adjustments needed for the interview process?|Will you require reasonable adjustments when interviewing?|Interview accommodations required?|Is there any accommodation you need during interviews?|Do you need us to make adjustments for your interview?',
    'Do you need adjustments during recruitment?|Are reasonable accommodations required for hiring?|Would you require any adjustments to be made to the recruitment process?|Recruitment accommodations needed?|Do you need any accommodations throughout our selection process?',
    'Do you need reasonable adjustments?|Are any accommodations required?|Will you require an accommodation?|Reasonable adjustments needed?|Do you need accommodations or adjustments?',
]


def draft(label, answers, binary):
    kind = 'single_select' if binary else 'text'
    options = [Option(value='n', label='No'), Option(value='y', label='Yes')] if binary else []
    field = FormField(id='q', name='q', label=label, type=kind, raw_type=kind, required=True, options=options)
    form = ApplicationForm(ats='greenhouse', board='cedar', job_id='1', title='Engineer',
                           apply_url='https://job-boards.greenhouse.io/cedar/jobs/1', source_url='', fields=[field])
    return draft_form(form, {'answers': answers}, {}, job={'company': 'Cedar Loop'}).answers['q']


@pytest.mark.parametrize('a,b,row', TEXT + [('Yes', 'No', row) for row in BINARY])
def test_phrasings(a, b, row):
    labels = row.split('|')
    binary = a == 'Yes'
    for source, target in zip(labels, labels[1:] + labels[:1]):
        assert draft(target, {}, binary).value is None
        for value, expected in [(a, 'y'), (b, 'n')]:
            answer = draft(target, {source: value}, binary)
            assert answer.value == (expected if binary else value), (source, target)
            assert not answer.needs_review


@pytest.mark.parametrize('first,second', [
    ('What name would you like us to call you?', 'Preferred name'),
    ('How would you like to be addressed?', 'Preferred name'),
    ('How much notice does your current employer require?', 'Notice period'),
    ('What is the notice period you are required to serve?', 'Notice period'),
    ('Please indicate your notice period (in days)', 'How many days of notice are required?'),
    ('Are you open to a relocation to Chicago?', 'Willing to move to Chicago?'),
    ('Would you be willing to come to the office?', 'Are you open to onsite work?'),
    ('Can you work on site in Chicago, IL?', 'Available to work from our Chicago, IL office?'),
    ('Can you be in the office 3 days a week?', 'On-site availability (3 days per week)'),
    ('Do you have any pending job offers?', 'Do you have any other offers at this time?'),
    ('Is there an offer deadline?', 'Are there deadlines for your other offers?'),
    ('When does your current offer expire?', 'What is the expiration date of your offer?'),
    ('Does the candidate have access to a car?', 'Is a car available to you?'),
    ('Have you ever taken the GRE?', 'Has the GRE been taken by you?'),
    ('GRE test score', 'What did you score on the Graduate Record Exam (GRE)?'),
    ('Please supply your LinkedIn profile URL', 'Your LinkedIn (profile link)'),
    ('Are you enrolled in full-time education?', 'Are you currently in education full time?'),
    ('Highest degree obtained', 'What is your highest degree to date?'),
    ('Do you require accommodations for interviews?', 'Will any interview adjustments be necessary?'),
    ('Do you need any adjustments for recruitment?', 'Are any adjustments required during the hiring process?'),
])
def test_more_phrasings(first, second):
    for source, target in [(first, second), (second, first)]:
        assert draft(target, {source: 'Confirmed'}, False).value == 'Confirmed'


@pytest.mark.parametrize('first,second', [
    ('Full legal name', 'Preferred full name'),
    ('Middle name', 'Your child’s middle name'),
    ('Preferred name', 'What name does your manager go by?'),
    ('Notice period in days', 'How many weeks of notice are required?'),
    ('Notice period', 'Do you have a notice period?'),
    ('Notice period', 'How much notice will your employer give you?'),
    ('Can you move?', 'Would you consider moving?'),
    ('Can you relocate to Boston?', 'Can you relocate from Boston?'),
    ('Can you work from our Boston office?', 'Can you work from our office?'),
    ('Can you work from our Boston office?', 'Can you work from our Boston office in May?'),
    ('Can you work onsite?', 'Can you work onsite on occasion?'),
    ('Available to work onsite 3 days weekly?', 'Willing to work onsite 3 days weekly?'),
    ('How many days a week can you work onsite?', 'Can you work onsite 3 days weekly?'),
    ('Are there any other offers?', 'Have you ever received any other offer?'),
    ('Is there an offer deadline?', 'Offer expiration date'),
    ('Are there any other offers?', 'Any offers or deadlines?'),
    ('Can you drive?', 'Do you drive?'),
    ('Are you licensed to drive?', 'Do you have a valid driver’s license?'),
    ('Do you drive?', 'Will you drive?'),
    ('Do you have a valid driving licence?', 'Do you hold a valid license?'),
    ('Have you got a car?', 'Are you the owner of a car?'),
    ('Access to a car', 'Access to a personal vehicle'),
    ('GRE total score', 'GRE quantitative reasoning score'),
    ('Have you sat for the GRE?', 'Have you passed the GRE?'),
    ('LinkedIn URL', 'LinkedIn username'),
    ('Highest degree earned', 'What is the highest degree you are pursuing?'),
    ('Are you a full time student?', 'Have you completed full time education?'),
    ('Are interview adjustments needed?', 'Are any adjustments needed during recruitment?'),
    ('Do you need adjustments?', 'What accommodations do you need?'),
    ('Do you need adjustments?', 'Does your partner need adjustments?'),
])
def test_distinct_facts(first, second):
    for source, target in [(first, second), (second, first)]:
        for binary in (False, True):
            assert draft(target, {source: 'Yes'}, binary).value is None


def test_saved_deck_uses_current_evidence_and_keeps_edits(tmp_path):
    from career_agent.applications import save_application_profile
    from career_agent.apply_deck import deck
    from career_agent.ats_drafting import Answer
    from career_agent.finder.backlog import Backlog
    from career_agent.store import Store

    store = Store(tmp_path)
    Backlog(store, 'scope')
    (tmp_path / 'apply-profile.json').write_text('{"answers":{"Preferred name":"Al"}}')
    for i, label in enumerate(['Full Legal Name', 'Legal name in full', 'Full Legal Name'], 1):
        field = FormField(id='n', name='n', label=label, type='text', raw_type='text', required=True)
        form = ApplicationForm(ats='greenhouse', board='cedar', job_id=str(i), title='Engineer',
                               apply_url=f'https://job-boards.greenhouse.io/cedar/jobs/{i}', source_url='', fields=[field])
        job = dict(company='Cedar Loop', title='Engineer', location='Chicago', ats='greenhouse', url=form.apply_url)
        answer = Answer(value='Alex Lin', source='job_answer' if i == 3 else 'profile.full_name', needs_review=False)
        store.put('scope', 'apply_card', f'finder-{i}', dict(
            finder_id=i, status='ready', version=1, job=job, offline=True, form=form.model_dump(),
            answers={'n': answer.model_dump()}, files={}, hashes={}, letter=''))

    for name in ('Alex May Lin', 'Alex Mei Lin'):
        save_application_profile(store, 'scope', dict(first_name='Alex', last_name='Lin',
                                 answers={'Full legal name': name}))
        for _ in range(2):
            cards = {c['finder_id']: c['answers']['n'] for c in deck(store, 'scope')['cards']}
            for i in (1, 2):
                assert cards[i]['value'] == name
                assert cards[i]['evidence'][0]['key'] == 'application.answers.Full legal name'
            assert cards[3]['value'] == 'Alex Lin'
            assert cards[3]['source'] == 'job_answer'


def test_paraphrase_cannot_reuse_an_opaque_option_id():
    assert draft('Open to relocating?', {'Willing to move?': 'n'}, True).value is None
    assert draft('Open to relocating?', {'Open to relocating?': 'n'}, True).value is None


WORDY = [
    ('Full legal name', 'Your entire legal name exactly as it appears on your government issued identification', 'Alex May Doe'),
    ('Middle name', 'What is your middle name in full, if you have one?', 'May'),
    ('Preferred name', 'What nickname do you go by?', 'Al'),
    ('Nickname', 'How would you prefer we address you?', 'Jo'),
    ('Notice period', 'How much advance warning would you have to give your current employer?', 'Two weeks'),
    ('Notice period', 'What amount of notice are you obligated to provide?', 'One month'),
    ('Notice period in weeks', 'In weeks, how much advance notice must you give?', '3'),
    ('Willing to relocate?', 'Is moving something you would consider?', None),
    ('Can you relocate?', 'Is it possible for you to relocate?', None),
    ('Do you need relocation assistance?', 'Would you require help with moving?', None),
    ('Can you work onsite?', 'Is it possible for you to work out of our office?', None),
    ('Available onsite in Denver 2 days a week?', 'Can you come into our Denver office twice a week?', None),
    ('Do you have other offers?', 'Are there any other job offers awaiting your decision?', None),
    ('Any offer deadlines?', 'Do you have any deadlines to respond to other job offers?', None),
    ('Offer deadline', 'By when do you have to make a decision on your other offer?', 'July 5'),
    ('Can you drive?', 'Do you have the ability to drive a car?', None),
    ('Valid driving license?', "Do you hold a current driver's licence?", None),
    ('Car ownership', 'Do you personally own a car?', None),
    ('Access to a car', 'Do you have a car you can use?', None),
    ('GRE taken?', 'Have you previously sat for the Graduate Record Examination?', None),
    ('GRE score', 'What was the score you obtained on the GRE?', '318'),
    ('LinkedIn URL', 'Where can we find your profile on LinkedIn?', 'linkedin.com/in/al'),
    ('Highest education level', 'What is the highest level of schooling you have finished?', 'College'),
    ('Highest degree', 'What is the most advanced academic degree you have earned?', 'BA'),
    ('Full time student?', 'Are you currently enrolled in school full time?', None),
    ('Do you need adjustments for recruitment?', 'Do you require any accessibility accommodations during our recruiting process?', None),
    ('Do you need interview accommodations?', 'Are there any adjustments we need to make for your interview?', None),
]


@pytest.mark.parametrize('source,question,value', WORDY)
def test_embedded_questions(source, question, value):
    for prefix in ('', 'Could you please let us know: ', 'For our records, kindly answer the following question: '):
        target = prefix + question
        assert draft(target, {}, value is None).value is None
        for saved, expected in ([(value, value)] if value else [('Yes', 'y'), ('No', 'n')]):
            assert draft(target, {source: saved}, value is None).value == expected, target
            assert draft(source, {target: saved}, value is None).value == expected, target


@pytest.mark.parametrize('source,other', [
    ('Preferred name', 'What nickname does your supervisor use?'),
    ('Full legal name', 'What was your legal name at birth?'),
    ('Notice period', 'How much advance warning will you receive?'),
    ('Notice period', 'What amount of advance notice in months must you give?'),
    ('Do you have offers?', 'Are you waiting for decisions from other employers?'),
    ('Any offer deadlines?', 'When are your pending offers due?'),
    ('Any offer deadlines?', 'Are you facing any interview deadlines?'),
    ('Can you drive?', 'Can you drive or own a car?'),
    ('Can you work onsite?', 'Whether you can work onsite depends on the location'),
    ('Willing to relocate?', 'Would you be unwilling to move?'),
    ('GRE score', 'What was the highest score you obtained on the GRE?'),
    ('Highest education level', 'Highest schooling you expect to finish'),
    ('Do you need recruitment accommodations?', 'Do you need workplace accessibility support?'),
    ('Do you need recruitment accommodations?', 'What adjustments do you need for hiring?'),
])
def test_embedded_qualifiers(source, other):
    target = 'Could you please let us know: ' + other
    for first, second in [(source, target), (target, source)]:
        assert draft(second, {first: 'Yes'}, True).value is None


@pytest.mark.parametrize('source,target', [
    ('Notice period', 'Please tell us how much advance warning you need to give your employer'),
    ('Nickname', 'Could you tell us what name you would like us to use?'),
    ('Any offers?', 'Please let us know if you have other pending job offers'),
    ('Any offer deadlines?', 'Kindly indicate whether you have deadlines tied to any competing offers'),
    ('Can you drive?', 'We would appreciate it if you could confirm that you can drive'),
    ('Have you taken the GRE?', 'Would you mind telling us whether you have already taken the GRE?'),
    ('Do you need recruitment adjustments?', 'For our recruiting process, do you have any accessibility needs?'),
])
def test_indirect_clauses(source, target):
    for first, second in [(source, target), (target, source)]:
        assert draft(second, {first: 'Confirmed'}, False).value == 'Confirmed'


@pytest.mark.parametrize('source', [
    'Do you own a car', 'Can you drive', 'Can you work onsite in Austin',
    'Are you willing to relocate', 'Do you need adjustments for interviews',
    'Do you have other offers', 'Have you taken the GRE',
])
def test_mutated_clauses(source):
    for replacement in ['your manager', 'you not', 'you possibly', 'you or your partner']:
        target = 'Please confirm: ' + source.replace('you ', replacement + ' ') + '?'
        assert draft(target, {source: 'Yes'}, True).value is None
        assert draft(source, {target: 'No'}, True).value is None

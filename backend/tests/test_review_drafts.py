from datetime import date

import pytest

from career_agent.apply_deck import complete_review
from career_agent.ats_drafting import draft_form
from career_agent.ats_schema import FormField, parse_posting
from career_agent.deck_answers import ApplyProfile, from_candidate_facts
from career_agent.deck_offline import fixture_schema
from career_agent.deck_profile_answers import education_answer
from career_agent.deck_greenhouse import hosted_answer
from career_agent.review_examples import review_examples
from career_agent.review_drafts import review_draft


def fact(key, value):
    return dict(key=key, id=key, value=value, quote=value, confidence=1, status='active')


WORK = [
    fact('experience.a.bullet.1', 'Built Python dashboards for a support team.'),
    fact('experience.a.start', 'Jan 2021'),
    fact('experience.a.end', 'Dec 2022'),
    fact('experience.b.title', 'Python developer'),
    fact('experience.b.start', 'Jan 2022'),
    fact('experience.b.end', 'Dec 2023'),
    fact('experience.c.title', 'Analyst'),
    fact('experience.c.start', 'Jan 2016'),
    fact('experience.c.end', 'Dec 2019'),
]


def draft(label, category, kind='boolean', options=(), rows=WORK, **preferences):
    field = FormField(id='question', name='question', label=label, type=kind, raw_type=kind, required=True,
                      options=[dict(value=str(n), label=option) for n, option in enumerate(options)])
    return review_draft(field, {'answer_preferences': preferences},
                        rows, date(2024, 6, 1), category)


@pytest.mark.parametrize(('question', 'category', 'expected'), [
    ('Do you have experience using Python?', 'experience', 'Yes'),
    ('Are you comfortable using Python?', 'proficiency', 'Yes'),
    ('Do you have at least 4 years of Python experience?', 'tenure', 'No'),
])
def test_inferences_require_review(question, category, expected):
    answer = draft(question, category)
    assert answer.value == expected
    assert answer.source == 'review draft' and answer.needs_review and answer.reason


def test_counts_overlapping_relevant_work_once():
    answer = draft('Years of experience with Python', 'tenure', 'number')
    assert answer.value == '3' and answer.evidence
    assert draft('Years of Rust experience', 'tenure', 'number') is None
    assert draft('Years of Python experience', 'tenure', 'single_select',
                 ['0', '1–2 years', '3+ years']).value == '2'


def test_software_menu_uses_employer_ids():
    rows = [fact('skills.z', 'Zig'), fact('skills.r', 'Rust')]
    assert draft('Which tools have you used?', 'skill', 'multi_select',
                 ['Java', 'Rust', 'Zig', 'None'], rows).value == ['1', '2']
    assert draft('Which tools have you used?', 'skill', 'multi_select',
                 ['Java', 'Scala', 'Neither'], rows) is None


@pytest.mark.parametrize('label, category, kind', [
    ('Are you proficient in Spanish?', 'language', 'boolean'),
    ('Have you worked in a clinic?', 'experience', 'boolean'),
    ('Tell us about a time you taught a class', 'narrative', 'textarea'),
    ('What experience do you have selling to nonprofits?', 'experience', 'text'),
    ('Preferred name | What would you like us to call you?', 'narrative', 'text'),
    ('Anything else?', 'narrative', 'textarea'),
    ('Prior names used / aliases', 'experience', 'text'),
    ('Why this role?', 'narrative', 'textarea'),
])
def test_no_guess_from_missing_evidence_or_recycled_resume_bullet(label, category, kind):
    assert draft(label, category, kind) is None


def test_respects_preferences_and_unrelated_categories():
    assert draft('What tools have you used?', 'skill', 'text', draft_unverified=False) is None
    assert draft('Are you a citizen?', 'citizenship') is None
    assert draft('Are you proficient in Spanish?', 'language', languages='Spanish, English').value == 'Yes'


def test_similar_role_estimate_uses_dated_work_once_and_excludes_internships():
    history = [*WORK, fact('experience.d.title', 'Operations intern'),
               fact('experience.d.start', 'Jan 2012'), fact('experience.d.end', 'Dec 2013')]
    answer = draft('How many years experience do you have in this role or similar roles?',
                   'tenure', 'number', rows=history)
    assert answer.value == '7' and answer.needs_review


def test_startup_and_interview_proposals_are_explicitly_unverified():
    startup = 'Do you have startup experience?'
    assert draft(startup, 'experience') is None
    founder = draft(startup, 'experience', rows=[fact('experience.x.title', 'Co-founder')])
    assert founder.value == 'Yes' and founder.needs_review and founder.evidence
    previous = draft('Have you interviewed with us before?', 'interview')
    assert previous.value == 'No' and previous.needs_review
    assert draft('Have you interviewed with us before?', 'interview', draft_unverified=False) is None


def field(key, label, raw_type='text'):
    return FormField(id=key, name=key, label=label, type='text', raw_type=raw_type, required=True)


def test_ashby_resume_school_and_interview_date_precede_writer_with_distinct_provenance():
    job = dict(company='Example lab', title='Research fellow')
    profile = dict(start_date='2029-01-03')
    record = fact('education.a.school', 'Sample College | Department of Biology')
    evidence = dict(education=[dict(record, source_kind='resume', source_ref='document')])
    form = fixture_schema(parse_posting('https://jobs.ashbyhq.com/example/781e5eab-96c0-4751-87ab-133bf786407b'))
    form.fields = [field('start', 'What is your ideal start date?'),
                   field('school', 'Education History — School', 'EducationHistory.school')]
    answers = {f.id: from_candidate_facts(f, job, profile, ApplyProfile(), evidence, {}, 'ashby',
                                          'United States', ai=True).model_dump() for f in form.fields}
    complete_review(form, dict(answers=answers, job=job), job,
                    (dict(profile, answer_preferences={}), None, dict(evidence, disclosures={}, rule_rows=[])), False)
    assert answers['school']['value'] == 'Sample College' and answers['school']['needs_review']
    assert answers['start']['value'] == profile['start_date'] and not answers['start']['needs_review']


def test_mailing_address_requires_complete_profile():
    form = fixture_schema(parse_posting('https://job-boards.greenhouse.io/example/jobs/1'))
    form.fields = [field('mail', 'Current mailing address')]
    profile = dict(street_address='12 Sample St', city='Portland', state='OR', postal_code='97201')
    assert draft_form(form, profile, {}).answers['mail'].value == '12 Sample St, Portland, OR 97201'
    del profile['postal_code']
    assert not draft_form(form, profile, {}).answers['mail'].value


@pytest.mark.parametrize('company, title, task, detail', [
    ('Sample lab', 'Research fellow', 'Manage studies of nesting birds.', 'Managed studies of seasonal changes in animal behavior.'),
    ('Example press', 'Editor', 'Develop stories for a local audience.', 'Developed stories on public housing for a local newspaper.'),
])
def test_motivation_uses_the_applicants_own_work_and_posted_responsibilities(company, title, task, detail):
    job = dict(company=company, title=title, description=task)
    example = fact('experience.x.bullet.1', detail)
    why = review_examples(job, [field('why', 'Why this company?')], [example])['why']
    assert company in why.value and task.lower().rstrip('.') in why.value.lower()
    assert why.needs_review and why.evidence[0]['quote'] == detail
    assert 'I ' + detail[0].lower() + detail[1:] in why.value


def test_education_month_must_match_the_requested_end_of_the_range():
    start = field('start-month--0', 'Start month')
    end = field('end-month--0', 'End month')
    dates = [fact('education.a.dates', 'Sep 2017 – 2020')]
    assert hosted_answer(start, {}, dates).value == 'September'
    assert not hosted_answer(end, {}, dates).value
    graduation = [fact('education.a.dates', 'June 2023')]
    assert hosted_answer(end, {}, graduation).value == 'June'
    assert not hosted_answer(start, {}, graduation).value


def test_motivation_does_not_substitute_for_an_unsupported_past_opinion():
    job = dict(company='Sample lab', title='Technician', description='Develop tests.')
    example = fact('experience.x.bullet.1', 'Developed tests for sampling water contamination.')
    question = field('past', 'What did you dislike about your last job? What interests you here?')
    assert not review_examples(job, [question], [example])


def test_undergraduate_gpa_respects_graduation_cutoff_and_ambiguous_degrees():
    question = "If you're less than 3 years out of school, what is your undergraduate GPA?"
    rows = [fact('education.a.degree', 'Bachelor of Science'), fact('education.a.dates', 'May 2023')]
    answer = draft(question, 'gpa', 'text', rows=rows, gpa='3.5')
    assert answer.value == '3.5' and answer.needs_review
    extra = fact('education.b.degree', 'Master of Science')
    assert not draft(question, 'gpa', 'text', rows=[*rows, extra], gpa='3.5')
    rows[1] = fact('education.a.dates', 'June 2021')
    assert not draft(question, 'gpa', 'text', rows=rows, gpa='3.5')


def test_school_menu_preserves_campus_code_while_text_omits_imported_department():
    rows = [fact('education.a.school', 'Example University, NC | School of Engineering')]
    school = field('school', 'School')
    assert education_answer(school, 'school', rows).value == 'Example University'
    menu = FormField(id='school', name='school', label='School', type='single_select', raw_type='select',
                     required=True, options=[dict(value=side, label=f'Example University - {side} Campus')
                                             for side in ('North', 'South')])
    assert education_answer(menu, 'school', rows).value == 'North'


def test_single_graduation_date_yields_reviewable_enrollment_estimate():
    for degree, year in [('Bachelor of Arts', '2018'), ('Master of Science', '2020')]:
        facts = [fact('education.a.degree', degree), fact('education.a.dates', 'May 2022')]
        for key, expected in [('start-year', year), ('start-month', 'September')]:
            answer = hosted_answer(field(key + '--0', key), {}, facts)
            assert answer.value == expected
            assert answer.needs_review and 'Estimated' in answer.reason

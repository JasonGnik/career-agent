import pytest

from career_agent.ats_drafting import Answer
from career_agent.ats_schema import FormField, Option
from career_agent.deck_answers import ApplyProfile
from career_agent.workday_fields import field_answer


def experience(key, label, facts, options=(), *, initial=None, required=True):
    kind = 'single_select' if options else 'textarea' if key == 'roleDescription' else 'text'
    field = FormField(id=key, name='formField-' + key, label=label, type=kind, required=required,
                      raw_type='prompt' if options else kind,
                      options=[Option(label=s, value=s) for s in options])
    return field_answer(field, initial or Answer(), 'My Experience', {'country': 'Canada'}, ApplyProfile(), facts)


def role(name, **details):
    return [dict(key=f'experience.{name}.{k}', value=v) for k, v in details.items()]


def test_work_history_uses_location_and_description_from_the_same_role():
    facts = role('short', company='Other', title='Assistant', start='June 2019', end='July 2019',
                 location='Other Town', bullet='Supported sales.')
    facts += role('long', company='Example', title='Engineer', start='May 2021', end='April 2024',
                  location='Remote', bullet='Built a search engine.')
    home = Answer(value='Home City', source='profile.location')
    location = experience('location', 'Location', facts, initial=home)
    assert location.value == 'Remote' and not location.needs_review
    description = experience('roleDescription', 'Role Description', facts)
    assert description.value == 'Built a search engine.' and description.needs_review
    assert description.evidence == [facts[-1]]


def test_required_location_without_job_evidence_never_claims_home_address():
    facts = role('job', company='Example', title='Engineer', start='May 2021', end='April 2024')
    home = Answer(value='Home City', source='profile.location')
    location = experience('location', 'Location', facts, initial=home)
    assert location.value == 'Canada' and location.needs_review
    assert 'inferred' in location.reason
    assert not experience('location', 'Location', facts, initial=home, required=False).value
    manual = Answer(value='South Campus', source='job_answer')
    assert experience('location', 'Location', facts, initial=manual) == manual


def test_school_search_removes_resume_date_and_location():
    facts = [dict(key='education.first.school', value='Example State University, VT | Example City May 2020')]
    answer = experience('school', 'School or University', facts)
    assert answer.value == 'Example State University'
    options = ['Example State University-East', 'Example State University-West']
    assert not experience('school', 'School or University', facts, options).value
    options.append('Example State University-Main Campus')
    main = experience('school', 'School or University', facts, options)
    assert main.value == 'Example State University-Main Campus' and main.needs_review


COMPLETED = "Bachelor's Degree - completed"
IN_PROGRESS = "Bachelor's Degree - in progress or not completed"


@pytest.mark.parametrize('when,expected', [('May 2020', COMPLETED), ('Sep 2016 – May 2020', COMPLETED), ('May 2099', IN_PROGRESS)])
def test_degree_uses_graduation_date_to_distinguish_completion_options(when, expected):
    facts = [dict(key='education.first.degree', value='Bachelor of Science in Math'),
             dict(key='education.first.dates', value=when)]
    answer = experience('degree', 'Degree', facts, [IN_PROGRESS, "Master's Degree - completed", COMPLETED])
    assert answer.value == expected and answer.needs_review
    assert answer.evidence == facts


def test_no_completion_claim_without_a_date_for_this_school():
    facts = [dict(key='education.first.degree', value='Bachelor of Science in Math'),
             dict(key='education.other.dates', value='May 2020')]
    answer = experience('degree', 'Degree', facts, [COMPLETED, IN_PROGRESS])
    assert not answer.value and answer.needs_review


def test_doctorate_exact_match_without_completion_options():
    facts = [dict(key='education.first.degree', value='Doctor of Philosophy in Chemistry')]
    answer = experience('degree', 'Degree', facts, ['PhD', 'JD'])
    assert answer.value == 'PhD' and not answer.needs_review


@pytest.mark.parametrize('degree,choices,expected', [
    ('Bachelor of Science in Math', ['BA', 'BBA', 'BSc'], 'BSc'),
    ('Bachelor of Arts in Math', ["Bachelor's (B.A., B.S., B.B.A.)", "Master's (M.A., M.S.)"],
     "Bachelor's (B.A., B.S., B.B.A.)"),
    ('Bachelor of Business Administration', ['BA', 'BBA', 'BS'], 'BBA'),
    ('Master of Science in Math', ['BS', 'MA', 'MS'], 'MS'),
    ('Bachelor of Science in Math', ['BS', 'BSC'], None),
    ('Bachelor of Science in Math', ['BA', 'BBA'], None),
    ('Bachelor of Science in Math', ['BS - completed', "Bachelor's (B.A., B.B.A.)"], None),
    ('Bachelor of Fine Arts', ['BA', 'BSc'], None),
])
def test_degree_abbreviations_require_an_explicit_program_and_unique_choice(degree, choices, expected):
    facts = [dict(key='education.first.degree', value=degree)]
    answer = experience('degree', 'Degree', facts, choices)
    assert answer.value == expected
    if expected:
        assert answer.evidence == facts and not answer.needs_review

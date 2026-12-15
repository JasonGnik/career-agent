"""Synthetic examples of stated seniority and independent experience requirements."""
import pytest

from career_agent.finder.criteria import Criteria, level_rejection, years_limit
from career_agent.finder.levels import posting_level, required_band


def search(*levels: str, **settings) -> Criteria:
    return Criteria(enabled_routes=[], experience_levels=list(levels), **settings)


@pytest.mark.parametrize(('levels', 'tag', 'fits'), [
    (('Entry', 'Associate'), 'Entry level', True),
    (('Entry', 'Associate'), 'Mid-Senior level', False),
    (('Mid-Senior',), 'Junior', False),
    (('Mid-Senior',), 'Mid level', True),
    (('Mid-Senior',), 'Director', False),
    (('Director',), 'Mid-Senior level', False),
    (('Director',), 'Director', True),
    (('Director',), 'Executive', False),
    (('Executive',), 'Director', False),
    (('Director', 'Executive'), 'VP', True),
    (('Entry', 'Director'), 'Mid-Senior level', False),
    (('Entry', 'Director'), 'Internship', False),
    ((), 'Executive', True),
])
def test_site_level_or_conflicting_title_can_make_a_role_plausible(levels, tag, fits):
    job = dict(title='Senior Engineer', site_seniority=tag)
    dispute = levels == ('Mid-Senior',) and tag in ('Junior', 'Director')
    assert (level_rejection(job, search(*levels)) is None) is (fits or dispute)
    if dispute:
        assert level_rejection(job, search(*levels, strict_seniority=True))


@pytest.mark.parametrize(('title', 'description', 'level'), [
    ('Junior Analyst', '', 'Entry'),
    ('Analyst', 'Seniority level: Junior', 'Entry'),
    ('Analyst', 'This is an early career position.', 'Entry'),
    ('Analyst', 'Director-level position', 'Director'),
    ('Analyst', 'This is not a director-level position.', None),
    ('Coordinator', 'This is a senior living community.', None),
    ('Analyst', 'This is a mid-level position.', 'Mid-Senior'),
    ('Staff Software Engineer', '', 'Mid-Senior'),
    ('Developer', 'We are seeking a staff engineer.', 'Mid-Senior'),
    ('Director of Engineering', '', 'Director'),
    ('Chief Marketing Officer', '', 'Executive'),
    ('Account Executive', '', None),
    ('Engineering Manager', 'Manage people and coach a team.', None),
    ('Senior Living Coordinator', 'Work with senior leaders.', None),
    ('Implementation Lead', '', None),
    ('Analyst', 'Report to the director.', None),
])
def test_stated_seniority(title, description, level):
    assert posting_level(dict(title=title, description=description)).stated_level == level


@pytest.mark.parametrize('title', ['Staff Pharmacist', 'Staff Writer', 'Staff Attorney', 'Staff Accountant'])
def test_occupational_staff_is_ambiguous_even_with_staff_tag(title):
    job = dict(title=title, site_seniority='Staff', description=f'We are seeking a {title}.')
    assert level_rejection(job, search('Entry')) is None
    assert level_rejection(dict(job, site_seniority='Mid-Senior level'), search('Entry'))


@pytest.mark.parametrize('description', [
    '5+ years hands-on technical support',
    'BS + 5 years of experience including 2 years with cloud tools',
    'Minimum qualifications:\n5+ years customer service',
    'Minimum of 5 years of experience in sales, software experience preferred',
    'Bachelor’s degree and 5 years of experience in finance or accounting',
    'Bachelor’s degree or equivalent experience and 5+ years of experience',
    '5+ years of experience, MBA preferred',
    '5+ years of experience (MBA preferred)',
    'Minimum 5 years of experience and certification preferred',
    'Required qualifications: 5+ years of experience. Preferred: 9 years in engineering.',
    'At least five years of relevant experience',
    '7 years in consulting or 5 years in operations',
    'BS + 8 years or MS + 5 years',
    '5+ years of experience, preferably in sales',
])
def test_clear_floors_apply_independently_of_tag(description):
    job = dict(description=description, site_seniority='Entry level')
    assert posting_level(job).years == 5
    assert level_rejection(job, search('Entry', experience_years=2, years_tolerance=2))
    assert level_rejection(job, search('Entry', experience_years=2, years_tolerance=3)) is None


@pytest.mark.parametrize(('description', 'band'), [
    ('Preferred qualifications:\n5+ years of experience\nRequirements:\n2 years of experience', (2, 2)),
    ('2 years to 5 years of experience', (2, 5)),
    ('2+ years required and 5+ years preferred', (2, 2)),
    ('5+ years of experience in sales preferred. 2+ years of experience required.', (2, 2)),
    ('Between 2 and 6 years of experience', (2, 6)),
    ('Between two and six years of experience', (2, 6)),
    ('2–8 years of experience or 5+ years in operations', (2, 8)),
    ('BS + 8 years or MS + 5 years or PhD + 2 years', (2, 2)),
    ('BS + 5 years including 2 years in sales or MS + 4 years', (4, 4)),
    ('BS + 8 years, MS + 3 years, or PhD + 5 years', (3, 3)),
    ('8 years with a BS, 5 years with an MS, or 2 years with a PhD.', (2, 2)),
    ('5+ years of experience OR 3+ years of experience', (3, 3)),
    ('Required: 5 years of experience or 2 years of experience with a graduate degree', (2, 2)),
    ('BS + 8 years or MS + 2 years\nMinimum 4 years in operations', (4, 4)),
])
def test_minima_across_paths(description, band):
    assert required_band(description, source_years=8) == band


@pytest.mark.parametrize('description', [
    'Optional:\n5+ years of experience',
    'Preferred skills and experience:\n5+ years of experience',
    '5+ years of experience preferred',
    '5 years of experience or fewer',
    'BS + 5 years or a graduate degree',
    'BS + 8 years; MS + 5 years; PhD with no experience',
    'Required: 5 years of experience or demonstrated equivalent expertise',
    '5 years of experience or equivalent practical training',
    'Up to 5 years of experience',
])
def test_ambiguous_floor_is_not_a_cut(description):
    job = dict(description=description, experience_years_min=5)
    assert level_rejection(job, search('Entry')) is None


def test_low_minimum_does_not_imply_entry_only():
    criteria = search('Director')
    assert level_rejection(dict(description='2+ years of experience'), criteria) is None
    assert level_rejection(dict(description='This is an entry-level position.'), criteria)
    assert level_rejection(dict(title='Analyst'), criteria) is None


def test_numeric_cap_and_level_default():
    assert years_limit(search('Associate', experience_years=2, years_tolerance=2, max_years_required=3)) == 4
    assert years_limit(search('Director', experience_years=10, max_years_required=8)) == 8
    assert years_limit(search(experience_years=4, years_tolerance=0)) == 4
    assert years_limit(search('Executive')) is None


@pytest.mark.parametrize(('title', 'level'), [
    ('Staff Project Manager', 'Mid-Senior'),
    ('Staff Program Manager', 'Mid-Senior'),
    ('Chief of Programs', 'Executive'),
])
def test_clear_title_rank_survives_role_selection(title, level):
    job = dict(title=title)
    assert posting_level(job).level == level
    assert level_rejection(job, search('Entry', target_roles=[title]))
    assert level_rejection(job, search(level, target_roles=[title])) is None
    assert level_rejection(dict(job, site_seniority='Entry level'), search('Entry')) is None


@pytest.mark.parametrize(('requested', 'title'), [
    ('Executive', 'Head of Programs'),
    ('Executive', 'Director of Operations'),
    ('Executive', 'Senior Director of Strategy'),
    ('Director', 'Senior Operations Manager'),
    ('Entry', 'Accounting Associate'),
    ('Entry', 'Associate Accountant'),
])
def test_inferred_title_rank_is_a_ceiling(requested, title):
    assert level_rejection(dict(title=title), search(requested)) is None


@pytest.mark.parametrize('requested', ['Mid-Senior', 'Director', 'Executive'])
@pytest.mark.parametrize('setting', ['target_roles', 'seed_titles'])
def test_requested_head_of_title_is_compatible_across_levels(requested, setting):
    criteria = search(requested, **{setting: ['Head of Product']})
    assert level_rejection(dict(title='Head of Product, Platform'), criteria) is None


def test_title_override_requires_the_specific_selected_role():
    criteria = search('Mid-Senior', target_roles=['Head of Product', 'Operations'])
    assert level_rejection(dict(title='Head of Operations'), criteria)
    assert level_rejection(dict(title='Head of Production'), criteria)
    assert level_rejection(dict(title='Head of Product', site_seniority='Director'), criteria)
    assert level_rejection(dict(title='Head of Product', description='13 years of experience required'), criteria)


@pytest.mark.parametrize('title', ['Junior Analyst', 'Mid-level Analyst', 'Analyst Intern'])
def test_explicit_career_stage_survives_ceiling(title):
    assert level_rejection(dict(title=title), search('Executive', target_roles=[title]))


@pytest.mark.parametrize('qualifier', ['retail experience is a plus', 'SQL skills preferred',
                                       'industry knowledge is helpful'])
def test_optional_specialty_keeps_general_minimum(qualifier):
    job = dict(description=f'5 years of experience in operations ({qualifier}).')
    assert posting_level(job).years == 5
    assert level_rejection(job, search('Entry'))
    assert level_rejection(job, search(experience_years=5, years_tolerance=0)) is None


@pytest.mark.parametrize('text', ['5 years of experience in operations (preferred).',
                                  '5 years of experience in operations (a plus).',
                                  '(5 years of experience preferred)'])
def test_optional_years_do_not_become_a_floor(text):
    assert required_band(text, source_years=5) is None


@pytest.mark.parametrize('fields', [{}, {'title': 'Junior Analyst'}, {'site_seniority': 'Entry level'}])
def test_full_range_is_visible_but_only_minimum_limits_eligibility(fields):
    job = dict(description='2–6 years of experience required', **fields)
    assessment = posting_level(job)
    assert '2–6 years required' in assessment.evidence
    assert assessment.years == 2
    assert level_rejection(job, search('Entry')) is None
    assert level_rejection(job, search(experience_years=1, years_tolerance=0))


@pytest.mark.parametrize('title', ['Senior Accountant', 'Senior Lead Engineer', 'Staff Project Manager'])
def test_targeted_role_cannot_override_an_explicit_senior_modifier(title):
    assert level_rejection(dict(title=title), search('Entry', target_roles=[title]))


def test_ambiguous_title_does_not_override_internship_only():
    assert level_rejection(dict(title='Head of Sales'), search('Internship', target_roles=['Head of Sales']))

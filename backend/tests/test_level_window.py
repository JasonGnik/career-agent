"""Synthetic Finder postings, independent of account and source data."""
from types import SimpleNamespace

import pytest

from career_agent.finder.levels import posting_level, required_band, within_years_window


@pytest.mark.parametrize(('required', 'user', 'tolerance', 'fits'), [
    (None, 0, 0, True),
    (9, None, 0, True),
    (1, 10, 1, True),
    (0, 0, 0, True),
    (3, 1.5, 1.5, True),
    (4, 1.5, 1.5, False),
    (2, 2, -1, True),
])
def test_years_window(required, user, tolerance, fits):
    assert within_years_window(required, user, tolerance) is fits


def test_range_uses_floor_for_level_and_window():
    description = '2–6 years of experience required'
    assessment = posting_level({'description': description, 'experience_years_min': 6})
    assert required_band(description) == (2, 6)
    assert (assessment.level, assessment.years) == ('Entry', 2)
    assert within_years_window(assessment.years, 1, 1)
    assert not within_years_window(assessment.years, 1)


@pytest.mark.parametrize(('description', 'years'), [
    ('Minimum 5 years of experience', 5),
    ('2-9 years of experience and 4 years in design', 4),
    ('2 years required, 5 years preferred', 2),
    ('2 years of experience (5 years preferred)', 2),
    ('5 years of experience preferred, 2 years required', 2),
    ('3 years of experience, 8 years preferred', 3),
    ('Minimum 2 years of experience; 7 years preferred', 2),
    ("Bachelor's and 6 years of experience or Master's and 2 years of experience", 2),
    ('BS + 5 years or MS + 2 years', 2),
    ('BS + 5 years\nMS + 2 years', 2),
    ('BS + 5 years\nMS + 2 years\n3 years in design required', 3),
    ('We are seeking a product manager with 5 years of experience.', 5),
    ('Bachelor’s degree with 6 years of experience\nOR\nMaster’s with 1 year of experience', 1),
    ('0 to 3 years of experience', 0),
])
def test_definite_minimum(description, years):
    assert posting_level({'description': description}).years == years


@pytest.mark.parametrize('description', [
    'Required qualifications:\n8 years of experience in design preferred. Other requirements apply.',
    'Preferred qualifications:\n8 years of experience',
    '8 years of experience is helpful',
    'Up to 8 years of experience',
    '8 years of experience not required',
    'The company has 10 years of experience.',
    'A team with 15 years of experience',
    'Our team has 8 years of experience',
    'Report to a director with 8 years of experience',
    "Bachelor's degree or 8 years of experience",
    '8 years of experience or equivalent education',
    '8 years in lieu of a degree',
    '8 years of experience OR a degree',
])
def test_uncertain_minimum_cannot_be_restored_by_source(description):
    result = posting_level({'description': description, 'experience_years_min': 8})
    assert result.years is None
    assert result.level == 'Unknown'


@pytest.mark.parametrize(('tag', 'expected'), [
    ('Internship', 'Internship'),
    ('Entry level', 'Entry'),
    ('Associate', 'Associate'),
    ('Mid-Senior level', 'Mid-Senior'),
    ('Director', 'Director'),
    ('Executive', 'Executive'),
    ('Not applicable', 'Mid-Senior'),
])
def test_site_precedes_title_on_objects_and_dicts(tag, expected):
    fields = dict(title='Senior Analyst', site_seniority=tag, experience_years_min=2)
    for job in (fields, SimpleNamespace(**fields)):
        result = posting_level(job)
        assert (result.level, result.years) == (expected, 2)


@pytest.mark.parametrize('title', ['Manager', 'Engineering Manager', 'Supervisor', 'Manager II'])
def test_management_is_not_a_seniority_requirement(title):
    result = posting_level(dict(title=title, description='Manage a team of 5. People management and direct reports.'))
    assert not result.people_manager
    assert result.level == 'Unknown'


@pytest.mark.parametrize(('title', 'description', 'expected'), [
    ('Assistant to the Director', 'Work with senior leadership.', 'Unknown'),
    ('Staff Accountant', 'Report to the senior manager.', 'Unknown'),
    ('Analyst', 'Seniority level\nEntry level', 'Entry'),
    ('Analyst', 'This is not a senior role.', 'Unknown'),
    ('Analyst', 'This is a senior role.', 'Mid-Senior'),
    ('Analyst', 'We are hiring a director of operations.', 'Director'),
    ('Senior Analyst', 'Manage a team.', 'Mid-Senior'),
    ('Junior Analyst', 'Work as a senior engineer’s assistant.', 'Entry'),
])
def test_level_describes_the_open_position(title, description, expected):
    assert posting_level(dict(title=title, description=description)).level == expected

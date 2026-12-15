from datetime import date

import pytest

from career_agent.finder.criteria import JobRecord
from career_agent.finder.facts import extract, years_required


def posting(text):
    return extract(JobRecord(title='', company='', location='', url='', posted_at=None,
                             description=text, route='', board=''), date(2026, 1, 1))


def test_each_requirement_retains_its_band_and_priority():
    job = posting('5 yrs service delivery\n3 yrs migration\nIdeal 10 yrs product leadership\n'
                  'Preferred qualifications:\n8 years of consulting\nRequirements:\n6–9 years in systems')
    assert [(r.low, r.high, r.preferred) for r in job.year_requirements] == [
        (5, 5, False), (3, 3, False), (10, 10, True), (8, 8, True), (6, 9, False)
    ]
    assert job.years == (6, 9)


@pytest.mark.parametrize('description', [
    '3 years in support, ideally 10 years of support.',
    '3 years in support (10 years preferred)',
    'Preferred: 10 years\n3 years minimum',
    '3 years in support\nIdeal candidate has 10 yrs product leadership',
    '3 years required and 10 years preferred.',
    '3 years of support. Ideal candidate has 10+ years of management experience.',
    '10 years preferred; 3 years required.',
    'Ideal qualifications:\n10+ years in support\nMinimum requirements:\n3 years in support',
])
def test_mixed_preferred_and_required_years(description):
    job = posting(description)
    assert sorted((r.low, r.preferred) for r in job.year_requirements) == [(3, False), (10, True)]
    assert job.years == (3, 3)


def test_preferred_years_do_not_turn_into_a_cut_from_provider_metadata():
    assert years_required('The ideal candidate has 10 years of product experience.', source=10) is None
    assert years_required('Required:\n6 years of experience in sales preferred', source=6) is None


def test_subsequent_range_uses_the_low_end():
    assert years_required('3 years in support and 4–9 years of sales experience') == (4, 9)


def test_preferred_skill_does_not_hide_a_later_required_band():
    job = posting('3 years with clients, preferably in retail, with at least 6 years in delivery.')
    assert job.years == (6, 6)
    assert all(not r.preferred for r in job.year_requirements)


def test_alternative_routes_do_not_lower_independent_minimum():
    job = posting('6 years in systems\n3 years in support or 2 years in consulting')
    assert job.years == (6, 6)


@pytest.mark.parametrize('anniversary', ['10 years strong', '20 years and counting', '10 years in business'])
def test_employer_anniversary_does_not_raise_a_requirement(anniversary):
    assert years_required('2 years of experience\n' + anniversary) == (2, 2)

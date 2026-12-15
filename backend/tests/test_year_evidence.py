"""Synthetic experience evidence for Finder's numeric screen."""
import pytest

from career_agent.finder.criteria import Criteria, level_rejection
from career_agent.finder.levels import posting_level, required_band


@pytest.mark.parametrize(('description', 'feed'), [
    ('Coordinate appointments.', 20),
    ('', 80),
    ('Pay $20.40/hour for 40 hours per week.', 40),
    ('Salary $80,000 per year.', 80),
    ('40+ years', 40),
    ('80+ years of innovation', 80),
    ('20 years in business serving patients.', 20),
    ('For 40 years we have served the community.', 40),
    ('With over 80 years of experience, we serve the region.', 80),
    ('Acme has 20 years of experience in home care.', 20),
    ('40 years of combined experience', 40),
    ('Must be at least 20 years old.', 20),
    ('$20–40 year round work', 40),
])
def test_unrelated_numbers_do_not_exclude(description, feed):
    job = dict(description=description, experience_years_min=feed)
    assert posting_level(job).years is None
    assert level_rejection(job, Criteria(enabled_routes=[], experience_levels=['Entry'])) is None


@pytest.mark.parametrize(('description', 'band'), [
    ('20+ years of professional experience required', (20, 20)),
    ('Minimum 20 years in nursing', (20, 20)),
    ('40 years of experience as a machinist', (40, 40)),
    ('20 years developing software', (20, 20)),
    ('Must have worked in a clinic for 5 years', (5, 5)),
    ('With 20 years of experience required', (20, 20)),
    ('20–25 years of clinical experience', (20, 25)),
    ('2–20 years of experience', (2, 20)),
    ('80+ years of excellence. Requires 2–4 years of experience.', (2, 4)),
    ('Acme has 40 years of experience, applicants need 3 years in retail.', (3, 3)),
    ('1.5–4 years of experience required', (1, 4)),
    ('2.0 to 5.0 years in sales', (2, 5)),
    ('$20.40/hour. Requires 2 years of experience.', (2, 2)),
])
def test_role_minimum_survives(description, band):
    assert required_band(description, source_years=80) == band

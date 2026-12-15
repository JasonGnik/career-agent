"""Synthetic Freehire listings through the public Finder constraint API."""
import json
from dataclasses import asdict

import pytest

from career_agent.finder.constraints import constraints
from career_agent.finder.criteria import Criteria
from career_agent.finder.decision import from_posting
from career_agent.finder.freehire import opening
from career_agent.finder.preferences import FinderPreferences


def listing(location, countries=(), mode='remote', description=''):
    job = opening(dict(company='Example', title='Coordinator', url='https://example.org/jobs/1',
                       location=location, countries=countries, work_mode=mode, description=description))
    assert job is not None
    return job


def matches(job, region='US', *, local=False):
    criteria = Criteria(enabled_routes=[], local_workplace=['On-site', 'Hybrid'] if local else [],
                        remote_ok=not local, locations=[region] if local else [], remote_regions=[region])
    return constraints(job, criteria, FinderPreferences())[0][0]


@pytest.mark.parametrize('code, country, city', [
    ('ar', 'Argentina', 'Córdoba'), ('co', 'Colombia', 'Medellín'),
    ('in', 'India', 'Noida'), ('ca', 'Canada', 'Winnipeg'),
])
def test_structured_codes_are_countries_but_bare_text_is_ambiguous(code, country, city):
    job = listing(f'Remote - {city}, {code}', [code.upper(), code])
    assert job.country_codes == (code,)
    assert matches(job) is False
    assert matches(job, country) is True
    assert matches(listing('Remote', [code])) is False
    assert matches(listing(f'Remote - {code}')) is None


@pytest.mark.parametrize('location, codes, expected', [
    ('Remote', ['co', 'us'], True),
    ('Remote', ['ar', 'ca', 'in', 'co'], False),
    ('Remote', ['ar', 'ca', 'in', 'us'], True),
    ('Remote', ['pk'], False),
    ('Remote', [None, {}, ''], None),
    ('Remote - Worldwide', ['gb'], True),
    ('Rural district', ['in'], False),
    ('Seattle, WA / Winnipeg, CA', ['ca'], True),
    ('Boston, MA (Hybrid); Remote - Canada', ['us', 'ca'], False),
    ('Remote - US; Toronto (Hybrid)', ['ca', 'us'], True),
])
def test_remote_alternatives(location, codes, expected):
    assert matches(listing(location, codes)) is expected


@pytest.mark.parametrize('location, expected', [
    ('Denver CO 80203', False),
    ('Denver, CO 80203 United States', False),
    ('CO 80203', False),
    ('123 Main St, Suite 2, Knoxville, TN 37901-1234, USA', False),
    ('Nashville, Tennessee 37201; United States', False),
    ('Reno, NV, 89501, United States; United States', False),
    ('Wichita, KS 67202, Denver, CO 80203', False),
    ('Knoxville, TN 37901; Austin, TX 78701', True),
    ('100 River Road, Paris, TX 75460, US', True),
    ('Austin, TX, Seattle, WA; United States', True),
    ('Seattle, WA; Unknown', None),
    ('United States', None),
])
def test_state_only_local_selection(location, expected):
    for codes in ([], ['us']):
        assert matches(listing(location, codes, 'onsite'), 'Texas', local=True) is expected


def test_state_selection_and_remote_restrictions():
    assert matches(listing('Buffalo, NY', ['us'], 'hybrid'), 'New York', local=True) is True
    assert matches(listing('Denver, CO', ['us']), 'Texas') is False
    assert matches(listing('Remote', ['us'], description='Must reside in Canada.')) is False
    assert matches(listing('Remote', ['ca'], description='Must reside in Texas.')) is True


def test_saved_posting_preserves_country_evidence_and_display_label():
    job = listing('Remote', ['co'])
    saved = from_posting(json.loads(json.dumps(asdict(job))))
    assert saved.location == job.location == 'Remote; co'
    assert matches(saved) is False
    assert matches(saved, 'Colombia') is True
    assert matches(saved, 'LATAM') is True

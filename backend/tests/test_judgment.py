"""Offline synthetic checks through the same decision and settings paths as Finder."""
import json
from dataclasses import replace
from datetime import date

import pytest
from pydantic import ValidationError

from career_agent.finder.criteria import Criteria, JobRecord, rule_checks
from career_agent.finder.decision import decide
from career_agent.finder.levels import posting_level
from career_agent.finder.options import Selections, derive, migrate
from career_agent.finder.preferences import FinderPreferences
from career_agent.finder.queue import save_settings, saved_settings
from career_agent.store import Store

JOB = JobRecord('Elm Clinic', 'Coordinator', 'Remote - US', '', None, 'Coordinate schedules.', 'public_boards', 'elmclinic')
REMOTE = Criteria(enabled_routes=[], local_workplace=[])
ENTRY = REMOTE.model_copy(update={'experience_levels': ['Entry']})
PAY = REMOTE.model_copy(update={'salary_min': 100_000})


def result(criteria, **fields):
    return decide(replace(JOB, **fields), criteria, date(2026, 1, 1), FinderPreferences())


@pytest.mark.parametrize('fields, clue', [
    (dict(site_seniority='Director', title='Junior Librarian'), 'title'),
    (dict(site_seniority='Entry level', title='Senior Claims Adjuster'), 'title'),
    (dict(site_seniority='Entry', description='Minimum 6 years of experience.'), '6 years'),
    (dict(site_seniority='Mid-Senior', experience_years_min=1), 'minimum'),
    (dict(site_seniority='Entry', description='This is a director-level role.'), 'posting'),
    (dict(site_seniority='Director', description='This is an entry-level role.'), 'posting'),
    (dict(site_seniority='Entry', description='You will set company-wide strategy.'), 'strategy'),
    (dict(site_seniority='Entry', title='Junior Analyst', description='This is a senior role.'), 'posting'),
])
def test_native_dispute(fields, clue):
    assert posting_level(fields).evidence.startswith('site says')
    decision = result(ENTRY, **fields)
    assert decision.decision == 'maybe' and clue in decision.reason
    assert posting_level(fields).evidence not in decision.matches
    assert result(ENTRY.model_copy(update={'strict_seniority': True}), **fields).decision == 'cut'


def test_independent_limits_and_management():
    assert result(ENTRY, site_seniority='Director', title='Senior Dentist').decision == 'cut'
    assert result(ENTRY, title='Senior Auditor').decision == 'cut'
    assert result(ENTRY, description='Minimum 7 years of experience.').decision == 'cut'
    personal = ENTRY.model_copy(update={'experience_years': 2, 'years_tolerance': 1})
    assert result(personal, site_seniority='Entry', experience_years_min=5).decision == 'cut'
    strict = ENTRY.model_copy(update={'strict_seniority': True})
    assert result(strict, title='Shift Manager', site_seniority='Entry',
                  description='Manage a team of 8. Five years of experience preferred.').decision == 'keep'


@pytest.mark.parametrize('text', [
    'Total compensation is USD 85k annually.',
    'Total cash compensation: $140,000.',
    'OTE includes commissions.',
    'Compensation package includes bonuses.',
])
def test_total_is_not_base(text):
    fields = dict(description=text, salary='USD 75000 annual')
    decision = result(PAY, **fields)
    assert decision.decision == 'maybe' and 'base unclear' in decision.reason
    assert result(PAY.model_copy(update={'require_published_floor': True}), **fields).decision == 'cut'
    assert result(PAY, description=text + ' Base salary: USD 65k-75k.').decision == 'cut'
    assert result(PAY, description=text + ' Base salary: USD 110k-125k.').decision == 'keep'


@pytest.mark.parametrize('fields', [
    dict(location='Remote - Puerto Rico', country_codes=('us',)),
    dict(location='Remote', country_codes=('pr',)),
])
def test_country_search_needs_confirmation(fields):
    decision = result(REMOTE, **fields)
    assert decision.decision == 'maybe' and 'Country eligibility' in decision.reason
    strict = REMOTE.model_copy(update={'strict_territory': True})
    assert result(strict, **fields).decision == 'cut'


def test_explicit_restrictions_and_alternatives():
    for text in ['Location: North America. Must reside in Canada.', 'Must work in Canada.', 'Remote - Canada only.',
                 'We cannot hire in the United States.', 'Must live in Puerto Rico.']:
        assert result(REMOTE, location='Remote - Worldwide', country_codes=('us',),
                      description=text).decision == 'cut'
    assert result(REMOTE, location='Remote - North America', country_codes=('ca',)).decision == 'cut'
    assert result(REMOTE, location='Remote - Canada only', country_codes=('us',)).decision == 'cut'
    assert result(REMOTE, description='Remote in North America. Must reside in Canada.').decision == 'cut'
    assert result(REMOTE, description='We only hire candidates in Canada.').decision == 'cut'
    assert result(REMOTE, location='Remote - North America / US').decision == 'keep'
    assert result(REMOTE, location='Remote - Worldwide').decision == 'keep'
    texas = REMOTE.model_copy(update={'remote_regions': ['Texas']})
    assert result(texas, description='Must reside in Texas.').decision == 'keep'
    assert result(texas, description='Must reside in California.').decision == 'cut'


def test_scoped_preferences_and_provenance(tmp_path):
    store = Store(tmp_path)
    flags = dict(strict_seniority=True, strict_territory=True, require_published_floor=True)
    selected = Selections(**flags)
    with store.db() as db:
        save_settings(db, 'first', selected)
        save_settings(db, 'second', Selections())
        row = db.execute("SELECT * FROM profile_facts WHERE scope='first' AND key='criteria.finder'").fetchone()
    assert row['source_kind'] == 'user_edit' and row['source_ref'] == 'settings/finder_criteria'
    assert json.loads(row['value']) == {'selections': selected.model_dump()}
    assert migrate(derive(saved_settings(store, 'first'))) == selected
    for key in flags:
        assert not getattr(saved_settings(store, 'second'), key)
        assert not getattr(Criteria(enabled_routes=[]), key)
        with pytest.raises(ValidationError):
            Selections(**{key: 'true'})


def test_discovery_preserves_disputes():
    posting = replace(JOB, site_seniority='Entry', title='Senior Librarian', location='Remote - Puerto Rico')
    checks = rule_checks(posting, ENTRY, date(2026, 1, 1))
    assert [check.met for check in checks] == [None, None]
    assert 'Country eligibility' in checks[0].note
    assert 'Senior' in checks[1].note


def test_independent_cut_still_wins_over_disputes():
    search = ENTRY.model_copy(update={'salary_min': 100_000})
    disputed = dict(site_seniority='Entry', title='Senior Librarian', location='Remote - Texas')
    assert result(search, **disputed, description='Base salary: USD 50k-60k.').decision == 'cut'
    assert result(search, **disputed, description='Must reside in Canada.').decision == 'cut'
    assert result(search, **disputed, description='Total compensation: USD 150k.').decision == 'maybe'

@pytest.mark.parametrize('fields', [
    dict(location='Remote - North America'),
    dict(location='Remote - California'),
    dict(description='Must reside in Texas.'),
    dict(description='Must be based in Boston, MA.'),
    dict(description='We cannot hire in California.'),
])
def test_known_us_regions_do_not_become_territory_exclusions(fields):
    assert result(REMOTE.model_copy(update={'strict_territory': True}), **fields).decision == 'keep'

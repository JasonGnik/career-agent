"""Synthetic evidence comparisons shared by the phrase and TF-IDF scorers."""
from dataclasses import replace
from datetime import date
import socket

import pytest

from career_agent.finder.criteria import Criteria, JobRecord
from career_agent.finder.decision import decide
from career_agent.finder.fit import fit_score, tfidf_fit_score
from career_agent.finder.preferences import FinderPreferences


JOB = JobRecord('', 'Registered Nurse', 'Remote, US', '', None, 'Provide patient care.', '', '')


def criteria(**settings):
    return Criteria(enabled_routes=[], target_roles=['Registered Nurse'], **settings)


@pytest.fixture(params=[fit_score, tfidf_fit_score])
def score(request):
    return request.param


def test_level_depends_on_selection_and_stated_scope(score):
    early = criteria(experience_levels=['Entry', 'Associate'])
    senior = criteria(experience_levels=['Mid-Senior'])
    entry = replace(JOB, site_seniority='Entry')
    clinical = replace(JOB, title='Senior Registered Nurse')
    assert score(entry, early, (), ()) > score(JOB, early, (), ()) > score(clinical, early, (), ())
    assert score(clinical, senior, (), ()) > score(entry, senior, (), ())
    for level in ('Executive', 'Director'):
        scoped = replace(JOB, site_seniority=level)
        assert score(scoped, early, (), ()) < score(JOB, early, (), ())
        assert score(scoped, criteria(experience_levels=[level]), (), ()) == 100
    assert score(clinical, criteria(), (), ()) == score(JOB, criteria(), (), ())


def test_reporting_and_management_are_not_seniority_evidence(score):
    early = criteria(experience_levels=['Entry'])
    duties = replace(JOB, description='Report to the executive director. Manage a team of four.')
    scope = replace(JOB, description='This is a director-level role.')
    assert score(duties, early, (), ()) == score(JOB, early, (), ()) > score(scope, early, (), ())


def test_years_use_low_end_and_preserve_tolerance(score):
    settings = criteria(experience_years=2, years_tolerance=2)

    def fit(text):
        return score(replace(JOB, description=text), settings, (), ())

    exact = fit('2 years of experience required.')
    assert exact == fit('2-8 years of experience required.')
    assert exact > fit('4 years of experience required.') > fit('5 years of experience required.')
    assert fit('10 years of experience preferred.') == fit('') > 0


def test_remote_only_and_local_selection(score):
    remote = criteria(local_workplace=[], remote_regions=['US'])
    local = criteria(remote_ok=False, locations=['Boston, MA'], local_workplace=['Hybrid'])
    office = replace(JOB, location='Boston, MA', remote_status='hybrid')
    unknown = replace(JOB, location='')
    assert score(JOB, remote, (), ()) > score(unknown, remote, (), ()) > score(office, remote, (), ())
    assert score(office, local, (), ()) > score(JOB, local, (), ())
    assert score(JOB, remote, (), ()) > score(replace(JOB, location='Remote, Canada'), remote, (), ())


def test_pay_and_employment_require_explicit_preferences(score):
    settings = criteria(salary_min=75000, employment_types=['Full-time'])
    full = replace(JOB, employment_type='Full-time', salary='$80,000 - $100,000 per year')
    partial = replace(full, salary='$60,000 - $90,000 per year')
    low = replace(full, salary='$50,000 - $65,000 per year')
    contract = replace(full, employment_type='Contract')
    assert score(full, settings, (), ()) > score(partial, settings, (), ()) > score(low, settings, (), ())
    assert score(full, settings, (), ()) > score(JOB, settings, (), ()) > score(contract, settings, (), ())
    assert score(full, criteria(), (), ()) == score(contract, criteria(), (), ()) == score(low, criteria(), (), ())


def test_duties_and_structured_skills(score):
    target = Criteria(enabled_routes=[], target_roles=['Data Analyst'])
    actual = replace(JOB, title='Specialist', description='You will build SQL dashboards.')
    incidental = replace(actual, description='Collaborate with colleagues who build SQL dashboards.')
    assert score(actual, target, (), ()) > score(incidental, target, (), ())
    assert score(replace(JOB, skills=('Triage',)), criteria(), (), (), ('triage',)) > score(
        JOB, criteria(), (), (), ('triage',))


def test_decision_runs_offline_and_keeps_uncertainty(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('Unexpected network access')

    monkeypatch.setattr(socket.socket, 'connect', forbidden)
    monkeypatch.setattr(socket, 'getaddrinfo', forbidden)
    settings = criteria(experience_years=2, experience_levels=['Entry'], local_workplace=[],
                        employment_types=['Full-time'], salary_min=75000, auto_apply_only=False)
    confirmed = replace(JOB, site_seniority='Entry', employment_type='Full-time',
                        experience_years_min=2, salary='$80,000 - $100,000 per year')
    today = date(2026, 1, 1)
    known = decide(confirmed, settings, today, FinderPreferences())
    uncertain = decide(JOB, settings, today, FinderPreferences())
    assert known.decision == 'keep'
    assert uncertain.decision == 'maybe'
    assert known.score > uncertain.score > 0


@pytest.mark.parametrize('change', [
    {'site_seniority': 'Executive'},
    {'site_seniority': 'Director'},
    {'title': 'Senior Registered Nurse'},
    {'description': '5-8 years of experience required.'},
    {'location': 'Hybrid - Boston, MA'},
    {'employment_type': 'Contract'},
    {'salary': '$50,000 - $65,000 per year'},
])
def test_explicit_conflicts_still_cut_before_scoring(change):
    settings = criteria(experience_years=2, experience_levels=['Entry'], local_workplace=[],
                        employment_types=['Full-time'], salary_min=75000, auto_apply_only=False)
    result = decide(replace(JOB, **change), settings, date(2026, 1, 1), FinderPreferences())
    assert result.decision == 'cut'
    assert result.score == 0

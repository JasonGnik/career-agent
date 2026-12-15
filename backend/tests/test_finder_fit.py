"""Synthetic comparisons for the two independent Finder scoring entry points."""
from dataclasses import replace

import pytest

from career_agent.finder.criteria import Criteria, JobRecord
from career_agent.finder.fit import fit_score, tfidf_fit_score


def job(title: str, description: str = '') -> JobRecord:
    return JobRecord('', title, '', '', None, description, '', '')


@pytest.mark.parametrize('score', [fit_score, tfidf_fit_score])
def test_role_evidence(score):
    criteria = Criteria(enabled_routes=[], target_roles=['Inventory Planner'])

    def fit(title: str, description: str = '') -> int:
        return score(job(title, description), criteria, (), ())

    direct = fit('Inventory Planner')
    duty = fit('Coordinator', 'You will work as an inventory planner.')
    mention = fit('Coordinator', 'You will work with an inventory planner.')
    assert 100 == direct > duty > mention > fit('Coordinator') == 0
    assert fit('Coordinator', 'You will own inventory planning.') > mention
    assert fit('Inventory Planner Recruiter') < direct
    assert fit('Senior Inventory-Planner II') == direct
    assert fit('Coordinator', 'Work with inventory planners. ' * 20) < duty


def test_phrase_order_is_visible_to_offline_comparison():
    criteria = Criteria(enabled_routes=[], target_roles=['Operations Research'])
    reverse = job('Research Operations')
    assert fit_score(reverse, criteria, (), ()) < tfidf_fit_score(reverse, criteria, (), ())


@pytest.mark.parametrize('score', [fit_score, tfidf_fit_score])
def test_skills_are_distinct_whole_terms(score):
    criteria = Criteria(enabled_routes=[], target_roles=['Technician'])
    skills = ('C++', 'R', 'quality control', 'Java', '.NET')

    def fit(text: str) -> int:
        return score(job('Technician', text), criteria, (), (), skills)

    missing = fit('')
    assert fit('C# Rust quality JavaScript network') == missing
    assert missing < fit('Partner with quality control') < fit('Perform quality-control')
    assert fit('Perform quality-control') < fit('Use C++, R, quality control, Java and .NET') == 100
    assert fit('C++') == fit('C++ ' * 50)


@pytest.mark.parametrize('score', [fit_score, tfidf_fit_score])
def test_explicit_evidence_and_unknowns(score):
    criteria = Criteria(enabled_routes=[], target_roles=['Baker'], must_have_keywords=['sourdough'])
    posting = job('Baker', 'Prepare sourdough')
    check = ('Location and remote work',)
    confirmed = score(posting, criteria, check, ())
    uncertain = score(posting, criteria, (), check)
    assert confirmed == 100 > uncertain > 0
    assert score(job('Baker'), criteria, check, ()) < confirmed
    assert score(posting, criteria, check * 3, check) == confirmed


@pytest.mark.parametrize('score', [fit_score, tfidf_fit_score])
def test_no_evidence_no_floor_or_metadata_effect(score):
    criteria = Criteria(enabled_routes=[], target_roles=['Museum Curator'], seed_titles=['Archivist'])
    posting = job('Florist')
    assert score(posting, criteria, (), ()) == 0
    assert score(posting, Criteria(enabled_routes=[]), (), ()) == 0
    alternate = job('Archivist', 'Catalog collections')
    changed = replace(alternate, posted_at='2026-01-01', route='other', direct_apply=True)
    assert score(alternate, criteria, (), (), ('catalog', 'index')) == score(
        changed, criteria, (), (), ('INDEX', 'catalog', 'index'))
    assert score(alternate, criteria, (), ()) == 100


@pytest.mark.parametrize('score', [fit_score, tfidf_fit_score])
def test_duty_and_other_team_in_one_sentence(score):
    posting = job('Coordinator', 'You will own inventory planning and collaborate with sales managers.')
    planner = Criteria(enabled_routes=[], target_roles=['Inventory Planner'])
    manager = Criteria(enabled_routes=[], target_roles=['Sales Manager'])
    assert score(posting, planner, (), ()) > score(posting, manager, (), ())

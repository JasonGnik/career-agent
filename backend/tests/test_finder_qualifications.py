from datetime import date

import pytest

from career_agent.finder.criteria import JobRecord
from career_agent.finder.facts import extract
from career_agent.finder.rule_profile import Profile
from career_agent.finder.rules import evaluate


def facts(text):
    return extract(JobRecord(company='', title='Consultant', description=text, location='', url='',
                             posted_at=None, route='', board=''), date(2026, 1, 1))


def rank(text, **criteria):
    decision = evaluate(facts(text), Profile(**criteria))
    assert decision.keep
    return decision.rank


@pytest.mark.parametrize('text,size', [
    ('Lead, coach, and develop a team of 5+ consultants', 5),
    ('Manage a customer success team of eight', 8),
    ('Supervise 3 employees', 3),
    ('Manage 5 software engineers', 5),
    ('Responsible for 5+ reports', 5),
    ('Must have 5 direct reports and lead cross-functional teams', 5),
    ('People-management experience required', None),
    ('You will have 6 direct reports', 6),
    ('Complete annual staff reviews and oversee team utilization', None),
    ('Experience managing a geographically dispersed team', None),
])
def test_management_and_size(text, size):
    requirement, = facts(text).management
    assert not requirement.preferred and requirement.team_size == size
    assert rank(text, management_experience='none') > rank('', management_experience='none')
    assert rank(text) == rank('')


def test_management_preference_and_capacity():
    work = 'Lead a team of 5-8 engineers'
    choices = {'management_experience': 'managed_1_4'}
    assert rank('Lead a team of 3', **choices) == rank('', **choices)
    assert rank('', **choices) < rank('Preferred skills:\n' + work, **choices) < rank(work, **choices)
    assert rank(work, management_experience='managed_5_plus') == rank('', management_experience='managed_5_plus')
    assert rank(work, management_experience='informal_lead') > rank('', management_experience='informal_lead')


def test_management_is_not_project_leadership_or_headcount():
    assert not facts('Join our team of 30. Our company has 500 employees. Manage 40 accounts. '
                     'Lead cross-functional teams by influence. No direct reports. People management not required.').management


def test_cut_uses_only_required_minimum_and_ideal_is_a_rank_penalty():
    settings = {'years': {'experience': 2, 'stretch': 3}}
    text = '3 years of consulting\n5+ total years of professional work experience'
    assert rank('3 years of consulting', **settings) < rank(text, **settings)
    assert rank(text, **settings) < rank(text + '\nIdeal: 10 years in leadership', **settings)
    assert evaluate(facts(text + '\n6–9 years in delivery'), Profile(**settings)).cut.rule == 'years'


@pytest.mark.parametrize('phrase', ['SOX testing', 'pharmacy', 'cybersecurity', 'Azure', 'Webflow',
                                     'workforce management', 'grid modeling', 'data center power', 'metrology'])
def test_specialties_are_rank_only_and_preferred_is_not_required(phrase):
    text = 'Experience in ' + phrase
    assert rank(text, skills=[phrase]) < rank('', skills=[phrase])
    assert rank(text, skills=['editing']) > rank('', skills=['editing'])
    assert rank('Preferred qualifications:\n' + text, skills=['editing']) == rank('', skills=['editing'])
    assert rank(text) == rank('')


def test_domain_and_arbitrary_phrase_overlap():
    profile = {'domains': ['Epic'], 'skills': ['contract negotiation']}
    neutral = rank('Requirements:\nCustomer workshops', **profile)
    assert rank('Required skills:\nHL7 and EHR integrations', **profile) < neutral
    assert rank('Required: Contract-negotiation', **profile) < neutral
    assert rank('Expertise in geospatial surveying required', **profile) > neutral
    assert rank('Experience with epicenter mapping', **profile) == neutral

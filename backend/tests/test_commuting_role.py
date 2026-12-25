from datetime import date

from career_agent.answer_rules import rule_answer
from test_deck_sensitive_review import field


def test_commute_uses_standing_preference_without_claiming_current_residence():
    commute = field('Are you happy commuting 3 days a week to the location on the job posting?', 'boolean')
    job = dict(company='Example')
    profile = dict(answer_preferences=dict(willing_any_location=True))
    assert rule_answer(commute, profile, job, [], date.today()).value == 'Yes'
    profile['answer_preferences']['willing_any_location'] = False
    assert not rule_answer(commute, profile, job, [], date.today())


def test_sponsorship_requires_country_and_confirmed_rights():
    question = field('Will you require the company to sponsor a visa or work permit now or in the future?', 'boolean')
    job = dict(company='Example', title='Manager - New York', location='New York; United States')
    us = 'United States'
    profile = dict(work_authorization={us: True}, visa_sponsorship={us: False})
    interview = {'work_authorization.status': 'us_citizen'}

    def answer(role, country=''):
        return rule_answer(question, profile, role, [], date.today(), country=country, interview=interview)

    result = answer(job)
    assert result.value == 'No' and result.needs_review
    assert not answer(job, 'United Kingdom')
    assert not answer(dict(job, title='Manager - London'))
    assert not answer(dict(job, location='London'))
    profile['visa_sponsorship'][us] = True
    assert not answer(job)

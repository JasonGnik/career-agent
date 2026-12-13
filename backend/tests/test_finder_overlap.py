from career_agent.finder.criteria import JobRecord
from career_agent.finder.overlap import overlap_key
from career_agent.finder.preferences import FinderPreferences


def posting(title, description):
    return JobRecord('Orbit', title, 'Chicago', 'https://example.org/jobs/1', None, description, 'fixture', 'orbit')


def test_profile_overlap_orders_without_vetoing_or_rewarding_keyword_repetition():
    facts = [{'key': 'skills.python', 'value': 'Python'},
             {'key': 'experience.vendor.title', 'value': 'Project manager'}]
    preferences = FinderPreferences(career_goals=['AI implementation'], behavioral_preferences=['Customer-facing'])
    score = overlap_key(facts, preferences)
    unrelated = posting('Copywriter', 'Write brochures.')
    relevant = posting('AI Implementation', 'Build customer-facing integrations using Python.')
    assert sorted([unrelated, relevant], key=score, reverse=True) == [relevant, unrelated]
    assert score(posting('Project Manager', 'Deploy software.')) > score(unrelated)
    assert score(posting('Engineer', 'PYTHON ' * 100)) == score(posting('Engineer', 'python')) > score(unrelated)
    assert score(posting('AI Engineer', 'Customer support')) > score(posting('Engineer', 'Support'))


def test_missing_career_evidence_keeps_order_and_ignores_personal_details():
    facts = [{'key': 'identity.email', 'value': 'engineer@example.org'},
             {'key': 'application.citizen.US', 'value': True},
             {'key': 'skills.misc', 'value': ['Engineer']},
             {'key': 'experience.vendor.company', 'value': 'Orbital'}]
    score = overlap_key(facts, FinderPreferences())
    jobs = [posting('Consultant', 'Design workflows.'), posting('Engineer', 'Orbital US')]
    assert sorted(jobs, key=score, reverse=True) == jobs
    assert score(jobs[0]) == score(jobs[1])

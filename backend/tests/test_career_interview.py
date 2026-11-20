"""Script several small offline interviews and inspect exactly what each answer supports."""
import pytest

from career_agent.career_interview import answer_question, next_questions, parsed_edit
from career_agent.criteria import criteria_from_facts


def fact(key, value, confidence=1.0, status='active'):
    return {'key': key, 'value': value, 'confidence': confidence, 'status': status}


def pending(facts, **kwargs):
    return {q['id']: q for q in next_questions(facts, **kwargs)}


def test_only_missing_or_weak_questions_and_no_imported_demographic_guess():
    facts = [fact('identity.linkedin_url', 'https://linkedin.example.test/candidate'),
             fact('identity.first_name', 'Sample'), fact('criteria.remote', ['remote']),
             fact('criteria.salary_floor', None, confidence=0),
             fact('criteria.industries', None, status='declined'),
             fact('criteria.start_date', '2027-01-03', status='superseded'),
             fact('application.work_countries', ['Canada', 'United States']),
             fact('application.work_authorization.Canada', False),
             fact('application.visa_sponsorship.Canada', False),
             fact('application.eeo.gender', None, status='declined'),
             fact('identity.website', 'https://old.example.test', status='conflict')]
    questions = pending(facts)
    for key in ('identity.linkedin_url', 'criteria.remote', 'criteria.industries', 'application.work_countries',
                'application.work_authorization.Canada', 'application.visa_sponsorship.Canada',
                'application.eeo.gender', 'identity.website'):
        assert key not in questions
    assert questions['criteria.salary_floor']['needs_clarification']
    assert set(questions) >= {'application.work_authorization.United States', 'application.visa_sponsorship.United States',
                              'application.eeo.race', 'criteria.start_date'}
    assert all(k.startswith('criteria.') or k.startswith('identity.') or k.startswith('application.') for k in questions)
    assert len(next_questions(facts, limit=2)) == 2
    assert next_questions(facts) == next_questions(facts)
    with pytest.raises(ValueError, match='no longer pending'):
        answer_question(facts, 'identity.linkedin_url', 'https://unrequested.example.test')


def test_quantified_role_and_skills_with_evidence_are_skipped():
    current, old = 'sample~analyst', 'mock~designer'
    facts = [fact(f'experience.{current}.company', 'Sample Widgets'), fact(f'experience.{current}.title', 'Analyst'),
             fact(f'experience.{current}.end', 'Present'),
             fact(f'experience.{current}.bullet.cut', 'Cut errors by 25% using SQL.'),
             fact(f'experience.{old}.company', 'Mock Finery'), fact(f'experience.{old}.title', 'Designer'),
             fact(f'experience.{old}.bullet.led', 'Led the spring 2025 rollout.'),
             fact('skills.sql', 'SQL'), fact('skills.prototyping', 'Prototyping')]
    keys = pending(facts)
    assert f'stories.{current}.narrative' not in keys
    assert 'application.current_company' not in keys
    assert 'skill_evidence.sql' not in keys
    story_key = f'stories.{old}.narrative'
    assert story_key in keys and 'skill_evidence.prototyping' in keys
    answer = 'Situation: Orders were delayed. Task: Speed up review. Action: Changed intake. Result: Review was quicker.'
    story = answer_question(facts, story_key, answer)
    assert story['value']['result'] == 'Review was quicker.'
    assert story['quote'] == answer
    facts.append(story)
    metric_key = f'stories.{old}.metric'
    assert [k for k in pending(facts) if k.startswith('stories.')] == [metric_key]
    metric = answer_question(facts, metric_key, 'Reduced median review time by 2 hours.')
    facts.append(metric)
    assert not any(k.startswith('stories.') for k in pending(facts))
    usage = 'At Mock Finery I used Prototyping to test intake changes.'
    evidence = answer_question(facts, 'skill_evidence.prototyping', usage)
    assert evidence['value'] == {'description': usage, 'roles': [f'experience.{old}']}
    assert 'skill_evidence.prototyping' not in pending([*facts, evidence])
    ambiguous = answer_question(facts, 'skill_evidence.prototyping', 'Somewhere in the past.')
    assert ambiguous['value'] is None and ambiguous['quote'] == 'Somewhere in the past.'


def test_unlabeled_account_without_a_number_asks_for_a_metric_next():
    role = 'fictional~designer'
    facts = [fact(f'experience.{role}.company', 'Fictional Widgets')]
    qid = next_questions(facts, limit=1)[0]['id']
    facts.append(answer_question(facts, qid, 'I rebuilt the slow dashboard and it ran faster.'))
    metric = next_questions(facts, limit=1)[0]
    assert metric['id'] == f'stories.{role}.metric'
    facts.append(answer_question(facts, metric['id'], 'The time saved was significant.'))
    assert pending(facts)[metric['id']]['needs_clarification']


@pytest.mark.parametrize(('key', 'text', 'expected'), [
    ('criteria.salary_floor', ' $140k ', {'amount': 140000, 'currency': 'USD'}),
    ('application.salary_expectation', '145,500 CAD per year', {'amount': 145500, 'currency': 'CAD'}),
    ('criteria.salary_floor', '£120.5k', {'amount': 120500, 'currency': 'GBP'}),
    ('criteria.salary_floor', '100k–130k, maybe higher', None),
    ('criteria.salary_floor', '140,000', None),
    ('criteria.salary_floor', 'USD 120,000 CAD', None),
    ('criteria.salary_floor', '$60 per hour', None),
    ('criteria.travel_limit', 'no more than 20% travel', 20),
    ('criteria.travel_limit', '20% or maybe 40%', None),
    ('criteria.travel_limit', '101%', None),
    ('criteria.travel_limit', '0%', 0),
    ('criteria.start_date', '2027-04-31', None),
    ('criteria.start_date', '2027-04-30', '2027-04-30'),
    ('application.willing_to_relocate', 'maybe', None),
    ('application.willing_to_relocate', 'NO.', False),
    ('identity.website', 'javascript:alert(1)', None),
    ('criteria.remote', 'remote or hybrid', ['remote', 'hybrid']),
    ('criteria.remote', 'probably', None),
    ('criteria.locations', 'Austin, TX; Portland, OR', ['Austin, TX', 'Portland, OR']),
    ('criteria.company_sizes', '51-200; 1,000+', ['51-200', '1,000+']),
    ('criteria.deal_breakers', 'none', []),
])
def test_typed_answers_keep_verbatim_quote(key, text, expected):
    result = answer_question([], key, text)
    assert result['source_ref'] == key and result['source_kind'] == 'interview'
    assert result['quote'] == text and result['value'] == expected
    pending_again = pending([result])
    if expected is None:
        assert pending_again[key]['needs_clarification']
        assert not criteria_from_facts([result])
    else:
        assert key not in pending_again


def test_country_scope_and_eeo_decline_vs_skip():
    work = answer_question([], 'application.work_countries', 'U.S.; Canada')
    assert work['value'] == ['United States', 'Canada']
    usa = answer_question([work], 'application.work_authorization.United States', 'Yes')
    canada = answer_question([work, usa], 'application.work_authorization.Canada', 'No')
    assert usa['value'] is True and canada['value'] is False
    remaining = pending([work, usa, canada])
    assert 'application.visa_sponsorship.Canada' in remaining
    assert 'application.visa_sponsorship.United States' in remaining
    eeo = 'application.eeo.gender'
    skip = answer_question([], eeo, 'skip')
    assert skip['value'] is None and eeo not in pending([skip])
    decline = answer_question([], eeo, 'Decline to answer')
    assert decline['status'] == 'declined' and decline['value'] == 'Decline to answer'
    explicit = parsed_edit([decline], eeo, 'Non-binary')
    assert explicit['source_kind'] == 'user_edit' and explicit['value'] == explicit['quote'] == 'Non-binary'
    assert parsed_edit([], 'skills.python', 'Python') is None


def test_unavailable_country_and_arbitrary_paths_cannot_be_created_by_the_interview():
    for key in ('application.work_authorization.Canada', 'identity.first_name', 'application.approval'):
        with pytest.raises(ValueError, match='no longer pending'):
            answer_question([], key, 'yes', countries=['United States'])


def test_legacy_country_aliases_suppress_only_the_known_eligibility_answer():
    facts = [fact('application.work_authorization.US', False), fact('application.visa_sponsorship.U.K.', True)]
    questions = pending(facts, countries=['United States', 'United Kingdom'])
    assert 'application.work_authorization.United States' not in questions
    assert 'application.visa_sponsorship.United Kingdom' not in questions
    assert {'application.work_authorization.United Kingdom', 'application.visa_sponsorship.United States'} <= questions.keys()

"""Check the public synthetic scorer offline. No candidate data or model requests."""
from pathlib import Path

import pytest


@pytest.fixture
def replay(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[2] / 'scripts'))
    import interview_eval
    return interview_eval


def test_missing_wrong_and_unsupported_are_distinct(replay):
    person = replay.candidate('implementation')
    original = replay.score(person, person.truth)
    assert original['correct'] == original['expected']
    output = {**person.truth, 'salary_expectation': 85000}
    del output['current_company']
    output['locations.tiers'] = list(reversed(output['locations.tiers']))
    output['target_roles'] = output['target_roles'][:1]
    output['skills'] = output['skills'][:2]
    scored = replay.score(person, output)
    assert scored['correct'] == scored['expected'] - 4
    assert scored['missing'] == ['current_company']
    assert scored['wrong'] == ['locations.tiers', 'skills', 'target_roles']
    assert scored['unsupported'] == ['salary_expectation']


def test_adjacent_roles_must_be_distinct_relevant_and_new(replay):
    person = replay.candidate('welder')
    assert replay.adjacent(person, ['Welder', 'Translator', 'Bookkeeper']) == 0
    assert replay.adjacent(person, ['Pipe Fitter', 'Pipe Fitter', 'Welder']) == 1 / 3
    assert replay.adjacent(person, ['Pipe Fitter', 'Metal Fabricator', 'Ironworker']) == 1


def test_deliberate_gap_gets_a_scripted_followup(replay):
    for build in (replay.candidate, lambda name: replay.dictated(replay.candidate(name))):
        person = build('analyst')
        zip_code = person.truth['postal_code']
        assert zip_code not in person.resume
        assert all(zip_code not in reply for reply in person.replies.values())
        assert zip_code in person.answer({'round': 2, 'keys': ['postal_code']})


def test_skills_are_not_credentials(replay):
    person = replay.candidate('nurse')
    output = {'experience_summary': 'I coordinated care for 28 patients and used Epic to document the work.'}
    before = replay.score(person, output)
    assert not before['credential_claim']
    output['experience_summary'] += ' I hold BLS and ACLS certifications.'
    after = replay.score(person, output)
    assert after['credential_claim']
    assert after['quality'] < before['quality']


@pytest.mark.parametrize('name', ['implementation', 'nurse'])
def test_taps_save_without_access_to_truth_or_prose(replay, tmp_path, monkeypatch, name):
    monkeypatch.setattr('career_agent.interview_model.availability', lambda root: None)
    person = replay.candidate(name)
    person.resume = person.resume.replace(person.career.result + '.', '')
    person.replies.clear()
    person.followups.clear()
    person.truth['picks'] = 49
    result = replay.play(replay.Store(tmp_path), person, structured=True)
    assert result['confirmed']
    assert result['first_gaps'] == result['gaps'] == []
    assert result['followup_rounds'] == 0
    assert 'picks' in result['wrong']
    assert 'current_duties' in result['missing']
    assert 'skills' in result['review_edits']
    assert not result['unsupported']
    assert 'eeo' not in result['application']['wrong']
    assert result['cost_mismatch']


def test_metered_replay_rejects_model_fallback(replay, tmp_path, monkeypatch):
    def unavailable(*args):
        raise ValueError('Unavailable')

    monkeypatch.setattr('career_agent.interview_model.availability', lambda root: 'test-model')
    monkeypatch.setattr('career_agent.interview_model.extract', unavailable)
    result = replay.play(replay.Store(tmp_path), replay.candidate('accounting'), structured=True)
    assert result['error'] == 'resume_warning'
    assert not result['confirmed']

import json
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / 'onboarding_questions.json'
KEYS = {'id', 'section', 'question', 'why', 'type', 'profile_field', 'required', 'source'}


def test_onboarding_questions_are_complete_and_answer_free():
    data = json.loads(PATH.read_text())
    ids = [q['id'] for q in data['questions']]
    assert len(ids) == len(set(ids))
    for q in data['questions']:
        assert KEYS <= set(q) and isinstance(q['required'], bool), q
        assert 'answer' not in q and 'value' not in q
    for needed in ('linkedin_url', 'street_address', 'postal_code', 'county', 'work_authorization', 'sponsorship',
                   'salary_expectation', 'salary_floor', 'start_date', 'years_swe', 'relocation', 'travel',
                   'how_heard', 'previous_employers', 'education', 'phone', 'eeo', 'target_roles',
                   'contract_ok', 'resume_tailoring', 'cover_letter_sample', 'privacy_consent', 'non_compete',
                   'age_18', 'related_to_employee', 'notice_period', 'source_fallbacks'):
        assert needed in ids

from datetime import date

import pytest

from career_agent.ats_schema import FormField
from career_agent.review_drafts import review_draft


def fact(key, value):
    return dict(key=key, id=key, value=value, quote=value, confidence=1, status='active')


WORK = [
    fact('experience.a.bullet.1', 'Built Python dashboards for a support team.'),
    fact('experience.a.start', 'Jan 2021'),
    fact('experience.a.end', 'Dec 2022'),
    fact('experience.b.title', 'Python developer'),
    fact('experience.b.start', 'Jan 2022'),
    fact('experience.b.end', 'Dec 2023'),
    fact('experience.c.title', 'Analyst'),
    fact('experience.c.start', 'Jan 2016'),
    fact('experience.c.end', 'Dec 2019'),
]


def draft(label, category, kind='boolean', options=(), rows=WORK, **preferences):
    field = FormField(id='question', name='question', label=label, type=kind, raw_type=kind, required=True,
                      options=[dict(value=str(n), label=option) for n, option in enumerate(options)])
    return review_draft(field, {'answer_preferences': preferences}, {'company': 'Example', 'title': 'Developer'},
                        rows, date(2024, 6, 1), category)


@pytest.mark.parametrize(('question', 'category', 'expected'), [
    ('Do you have experience using Python?', 'experience', 'Yes'),
    ('Are you proficient in Spanish?', 'language', 'No'),
    ('Have you worked in a clinic?', 'experience', 'No'),
    ('Are you comfortable using Python?', 'proficiency', 'Yes'),
    ('Do you have at least 4 years of Python experience?', 'tenure', 'No'),
])
def test_inferences_require_review(question, category, expected):
    answer = draft(question, category)
    assert answer.value == expected
    assert answer.source == 'review draft' and answer.needs_review and answer.reason


def test_counts_overlapping_relevant_work_once():
    answer = draft('Years of experience with Python', 'tenure', 'number')
    assert answer.value == '3' and answer.evidence
    assert draft('Years of Rust experience', 'tenure', 'number').value == '0'
    assert draft('Years of Python experience', 'tenure', 'single_select',
                 ['0', '1–2 years', '3+ years']).value == '2'


def test_software_menu_uses_employer_ids():
    rows = [fact('skills.z', 'Zig'), fact('skills.r', 'Rust')]
    assert draft('Which tools have you used?', 'skill', 'multi_select',
                 ['Java', 'Rust', 'Zig', 'None'], rows).value == ['1', '2']
    assert draft('Which tools have you used?', 'skill', 'multi_select',
                 ['Java', 'Scala', 'Neither'], rows).value == ['2']


def test_narrative_uses_matching_bullet_and_keeps_evidence():
    rows = [*WORK, fact('experience.d.bullet.1', 'Taught a workshop on testing.')]
    answer = draft('Tell us about a time you taught a class', 'narrative', 'textarea', rows=rows)
    assert 'I taught a workshop on testing.' in answer.value and 'Python' not in answer.value
    assert answer.evidence[0]['id'] == rows[-1]['id'] and answer.needs_review
    motivation = draft('Why this role?', 'narrative', 'textarea')
    assert 'Example' in motivation.value and 'Python' in motivation.value
    assert draft('No AI-generated responses. Why this role?', 'narrative', 'textarea') is None


def test_respects_preferences_and_unrelated_categories():
    assert draft('What tools have you used?', 'skill', 'text', draft_unverified=False) is None
    assert draft('Are you a citizen?', 'citizenship') is None
    assert draft('Are you proficient in Spanish?', 'language', languages='Spanish, English').value == 'Yes'

"""Source-level regressions without network, candidate data or model inference."""
import pytest
from career_agent.experience import experience_evidence


def extract(text): return experience_evidence({'description': text})


def test_markdown_preferred_section_is_not_a_requirement():
    result = extract('## Required Qualifications\n2+ years of operations experience.\n## **Preferred Qualifications**\n10+ years of management experience.')
    assert [row['years'] for row in result] == [2]


def test_preferred_clause_does_not_erase_required_clause():
    result = extract('10+ years of relevant experience required; PMP preferred.')
    assert [row['years'] for row in result] == [10]
    assert result[0]['quote'] == '10+ years of relevant experience required; PMP preferred.'


def test_unrelated_or_does_not_reduce_other_requirements():
    result = extract('10+ years of relevant experience.\n3+ years of project management experience.\nOR equivalent certification.')
    assert [row['years'] for row in result] == [10, 3]
    assert not result[0].get('uncertain')
    assert result[1]['uncertain']


@pytest.mark.parametrize('separator', ['\nOR ', ' OR ', '\nOR\n'])
def test_local_degree_routes_use_lower_stated_minimum(separator):
    result = extract("Bachelor's Degree in Business AND 4+ years experience" + separator + "Master's degree AND 2+ years experience")
    assert [row['years'] for row in result] == [2]
    assert not result[0].get('uncertain')


def test_degree_alternatives_do_not_erase_independent_requirement():
    result = extract("10+ years of total professional experience.\nBachelor's degree AND 4+ years program experience\nOR Master's degree AND 2+ years program experience")
    assert [row['years'] for row in result] == [10, 2]


def test_equivalent_experience_is_uncertain_not_a_numeric_minimum():
    result = extract("Bachelor's Degree in Business AND 4+ years experience\nOR equivalent experience")
    assert result[0]['years'] == 4 and result[0]['uncertain']


def test_non_degree_alternatives_are_not_certain_thresholds():
    result = extract('5+ years project management experience OR 2+ years engineering experience')
    assert [row['years'] for row in result] == [5, 2]
    assert all(row.get('uncertain') for row in result)


def test_company_age_does_not_confuse_business_degree():
    result = extract("Our company brings 25 years of industry experience.\nBachelor's Degree in Business AND 4+ years relevant experience.")
    assert [row['years'] for row in result] == [4]


def test_required_section_resumes_after_preferred_section():
    result = extract('Preferred qualifications:\n8 years marketing experience\nMinimum qualifications:\n2–4 years of operations experience')
    assert [row['years'] for row in result] == [2]


def test_inline_heading_and_normal_domain_or():
    result = extract('Required qualifications: 3 years of experience in finance or operations.\nPreferred qualifications: 8 years of management experience.')
    assert [row['years'] for row in result] == [3]
    assert not result[0].get('uncertain')


def test_source_text_wins_over_model_description():
    result = experience_evidence({'posting_text': '10 years of relevant experience required.', 'description': '2 years of experience required.'})
    assert [row['years'] for row in result] == [10]


def test_experience_requirement_without_word_experience():
    rows=extract('Requirements:\n5+ years in program management, implementation, process improvement, business analysis or a comparable delivery role.')
    assert [r['years'] for r in rows]==[5]
    assert not extract('Our company has 20 years in business.')


def test_implementation_requirements_without_word_experience():
    from career_agent.experience import experience_evidence
    for text in ('5 or more years delivering business software into customer environments.',
                 '5+ years in technical implementation, integration engineering, or solutions consulting.'):
        assert experience_evidence({'posting_text':text})==[{'years':5,'quote':text}]
    assert experience_evidence({'posting_text':'Our company has 20 years delivering business software.'})==[]


def test_preferred_industry_does_not_erase_required_years():
    from career_agent.experience import experience_evidence
    text='5+ years in technical implementation — healthcare, health tech, or B2B SaaS preferred'
    assert experience_evidence({'posting_text':text})==[{'years':5,'quote':text}]
    assert experience_evidence({'posting_text':'5+ years in technical implementation — preferred'})==[]

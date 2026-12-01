from career_agent.ats_drafting import _eligibility_scope
from career_agent.ats_drafting import Answer
from career_agent.ats_schema import FormField
from career_agent.workday_fields import acceptable_prompt_prefill, closest_option, complete_date_text


def test_school_prefers_unique_main_campus():
    labels = ['Example State University-Brandywine', 'Example State University-Main Campus',
              'Example State University-Altoona']
    assert closest_option('Example State University', labels) == 1


def test_category_option_still_matches_exactly():
    assert closest_option('Job Board', ['Job Board', 'Referral', 'Social Media']) == 0


def test_employer_named_sponsorship_question_is_visa_sponsorship():
    q = ('will you now or in the future require immigration sponsorship by acme to attain or maintain your '
         'employment eligibility (i.e. h-1b e-3 tn or any immigration work authorization)?')
    assert _eligibility_scope(q, 'Acme') == ('visa_sponsorship', None)


def test_branch_campus_is_not_an_acceptable_prefill():
    hint = 'Example State University'
    assert not acceptable_prompt_prefill(hint, 'Example State University-Brandywine')
    assert acceptable_prompt_prefill(hint, 'Example State University-Main Campus')
    assert acceptable_prompt_prefill(hint, 'Example State University')
    assert acceptable_prompt_prefill('', 'Already chosen')
    assert not acceptable_prompt_prefill(hint, 'Select One')
    assert not acceptable_prompt_prefill(hint, '')


def test_ambiguous_branch_campuses_are_not_auto_picked():
    labels = ['Example State University-Brandywine', 'Example State University-College of Medicine']
    assert closest_option('Example State University', labels) is None
    assert not acceptable_prompt_prefill('Example State University', labels[0])


def test_complete_date_text_requires_day():
    def part(name, label, value=None):
        field = FormField(id=name, name=name, label=label, type='unsupported', required=False, raw_type='text')
        return field, Answer(value=value)
    month, m = part('dateSectionMonth-input', 'Month', '12')
    day, d = part('dateSectionDay-input', 'Day', '1')
    year, y = part('dateSectionYear-input', 'Year', '2026')
    text, parts = complete_date_text([month, day, year], {month.id: m, day.id: d, year.id: y})
    assert text == '12/01/2026' and len(parts) == 3
    text, _ = complete_date_text([month, year], {month.id: m, year.id: y})
    assert text is None


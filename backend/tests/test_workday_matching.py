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


def test_employer_named_sponsorship_with_us_student_visa_examples():
    from career_agent.ats_drafting import sponsorship_scope

    question = ('will you now or in the future require immigration sponsorship by acme to attain or '
                'maintain your employment eligibility (i.e. h-1b, e-3, tn, o-1, f-1 cpt/opt, '
                'f-1 stem opt or any immigration work authorization requiring a written submission '
                'from acme to a government agency or educational institution)?')
    assert sponsorship_scope(question, 'Acme', 'United States') == ('both', 'United States', False)
    assert sponsorship_scope(question, 'Acme', 'Canada') is None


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



def test_us_sponsorship_and_authorization_variants():
    from career_agent.application_judgment import normalize
    cases = {
        'Do you currently, or will you in the future, need visa sponsorship to work in the United States (e.g. H-1B)?':
            ('visa_sponsorship', None),
        'If you reside in the United States, do you require visa sponsorship now or in the future?':
            ('visa_sponsorship', None),
        'Will you now or in the future require sponsorship for employment in the United States?':
            ('visa_sponsorship', None),
        'Are you legally authorized to work in the United States for any US employer now and in the future?':
            ('work_authorization', 'United States'),
        'Do you now, or will you in the future, require sponsorship for employment visa status (e.g., H-1B visa status, etc.) to work legally?':
            ('visa_sponsorship', None),
        'Will you now or in the future require employer sponsorship to work in the country where this position is located?':
            ('visa_sponsorship', None),
        'Will you now or in the future require employment visa sponsorship?': ('visa_sponsorship', None),
    }
    for question, expected in cases.items():
        assert _eligibility_scope(normalize(question).rstrip('?.: '), 'Acme') == expected


def test_reside_and_based_labels_map_to_location():
    from career_agent.ats_drafting import LABELS
    assert LABELS['where do you currently reside'] == 'location'
    assert LABELS['where are you based from today'] == 'location'
    assert LABELS['what city do you currently reside in'] == 'city'


def test_sponsorship_option_restating_no_is_selected():
    from career_agent.ats_drafting import _profile_choice
    from career_agent.ats_schema import FormField, Option as FormOption
    field = FormField(id='q', name='q', raw_type='select', label='If you reside in the United States, do you require visa sponsorship now or in the future?',
                      type='single_select', required=True,
                      options=[FormOption(label='No, I do not require sponsorship now or in the future', value='n'),
                               FormOption(label='Yes, I will require sponsorship now or in the future', value='y')])
    assert _profile_choice(field, 'No', 'profile.visa_sponsorship.united states', {}) == 'n'


def test_private_prior_employment_answer_resolves_ambiguous_affiliates():
    from career_agent.ats_schema import Option
    from career_agent.deck_answers import ApplyProfile, StandardAnswer, resolve_screening_answer
    from career_agent.workday_fields import field_answer

    field = FormField(id='prior', name='prior', label='Have you worked for Example or its affiliates?',
                      type='single_select', raw_type='radio', required=True,
                      options=[Option(value='1', label='Yes'), Option(value='2', label='No')])

    def resolve(*, private=True, flag=False, pattern='^have you worked for example or its affiliates$', employer='Other'):
        cfg = ApplyProfile(previous_employers=[employer],
                           standard_answers=[StandardAnswer(match=[pattern], answer='No', flag=flag)])
        cfg._private_rule_count = int(private)
        draft = resolve_screening_answer(field, {'company': 'Example'}, {}, ats='workday', cfg=cfg)
        return field_answer(field, draft, 'My Information', {'_employer': 'Example'}, cfg, [])

    answer = resolve()
    assert answer.value == '2' and not answer.needs_review
    assert resolve(private=False).needs_review
    assert resolve(flag=True).needs_review
    assert resolve(pattern='worked for').needs_review
    assert resolve(employer='Example').needs_review
    field.options[1].label = 'No, except temporary staff'
    assert resolve().needs_review


def test_sponsorship_time_and_country_are_independent():
    from career_agent.ats_drafting import sponsorship_scope

    for when in ('any time', 'at any time', 'at any point'):
        question = f'will you now or {when} in the future require sponsorship to work in the US?'
        assert sponsorship_scope(question, 'Acme', 'Canada') == ('both', 'United States', False)
    assert sponsorship_scope('will you in the future require sponsorship?', 'Acme', 'Canada') == (
        'future', 'Canada', False)

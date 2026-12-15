from datetime import date, timedelta

from career_agent.interview_schema import FIELDS
from career_agent.interview_text import extract


def test_relative_start_and_letter_preferences():
    start = (date.today() + timedelta(days=14)).isoformat()
    assert extract('I can start two weeks from now.') == {'start_date': start}
    assert extract('in 14 days', 'start_date') == {'start_date': start}
    assert extract('No', 'cover_letters') == {'cover_letters': False}
    assert extract('Warm', 'cover_letter_voice') == {'cover_letter_voice': 'warm'}


def test_one_message_can_answer_several_topics_out_of_order():
    reply = ("I want QA engineer roles in Chicago or Austin, hybrid or remote. "
             "I have five years of experience, a bachelor's degree and need at least $90k. "
             "I can travel up to 25%, but prefer 10%.")
    assert extract(reply, 'legal_name') == {
        'families.wanted': ['qa_test_engineer'],
        'locations.tiers': [['chicago_il', 'austin_tx']],
        'work_modes': ['hybrid', 'remote'],
        'years.experience': 5,
        'degree.held': 'bachelor',
        'pay.minimum_annual_usd': 90000,
        'travel.cut_above': 't11_25',
        'travel.rank_lower_above': 't0_10',
    }


def test_aliases_preserve_stance_ties_and_order():
    reply = ("I want technical account manager roles, I'd consider customer success but don't want project management. "
             "Locations Chicago and Seattle then NYC. Family limits customer success up to Associate. "
             "Ranking order Higher pay first then Less travel first.")
    assert extract(reply) == {
        'families.wanted': ['technical_account_manager'],
        'families.nearby': ['customer_success'],
        'families.excluded': ['project_program_manager'],
        'locations.tiers': [['chicago_il', 'seattle_wa'], ['new_york_ny']],
        'levels.family_limits': [{'family': 'customer_success', 'max_level': 'associate'}],
        'ranking.order': ['higher_pay', 'less_travel'],
    }


def test_explicit_application_facts_and_review_pace():
    reply = ("My name is Sam Example, I live in Denver. sam@example.com. "
             "I'm authorized to work in the US and do not need sponsorship, no clearance, "
             "willing to get clearance. I can start 2030-03-14 with two weeks notice. "
             "I won't relocate. One hundred jobs a week.")
    assert extract(reply, 'legal_name') == {
        'legal_name': 'Sam Example', 'email': 'sam@example.com', 'city': 'Denver',
        'authorized': True, 'work_authorization.needs_sponsorship': False,
        'clearance.held': 'none', 'clearance.will_obtain': True,
        'start_date': '2030-03-14', 'notice_period': '2 weeks',
        'willing_to_relocate': False, 'picks': 100, 'period': 'week',
    }


def test_uncertainty_conflicts_and_negation_are_not_yes():
    assert extract("I'm not a US citizen, I might need sponsorship. I'm pursuing a master's.") == {}
    assert extract("I need sponsorship. I don't need sponsorship.") == {}
    assert extract('I am on OPT.') == {'work_authorization.status': 'student_visa_opt'}
    assert extract("I can't relocate. I can't travel up to 40%.") == {'willing_to_relocate': False}
    assert extract("I am not sure", 'work_authorization.needs_sponsorship') == {}


def test_every_displayed_option_can_be_spoken_as_a_follow_up():
    for key, field in FIELDS.items():
        for value, title in field['options'].items():
            expected = {'tiers': [[value]], 'multi': [value]}.get(field['kind'], value)
            assert extract(title, key) == {key: expected}


def test_focus_does_not_truncate_dictation_or_turn_unknowns_into_names():
    assert extract('I want QA engineer roles in Chicago or Austin, hybrid or remote', 'families.wanted') == {
        'families.wanted': ['qa_test_engineer'],
        'locations.tiers': [['chicago_il', 'austin_tx']],
        'work_modes': ['hybrid', 'remote'],
    }
    assert extract("I'm not a US citizen", 'legal_name') == {}
    assert extract('casey at example dot com', 'email') == {'email': 'casey@example.com'}


def test_conflicting_or_temporary_answers_do_not_fill_gaps():
    assert extract("I need sponsorship, but I don't need sponsorship") == {}
    assert extract("I do not need sponsorship now, but I will need it later") == {}
    assert extract("I have a degree in marketing", 'families.wanted') == {}
    assert extract("QA engineer", 'legal_name') == {}
    assert extract("I have no clearance but I'm willing to obtain one") == {
        'clearance.held': 'none', 'clearance.will_obtain': True,
    }


def test_list_and_daily_cadence_without_labels():
    assert extract('I want QA engineer, data analyst and business analyst roles in Boston. 15 jobs daily.') == {
        'families.wanted': ['qa_test_engineer', 'data_analyst', 'business_analyst'],
        'locations.tiers': [['boston_ma']],
        'picks': 15, 'period': 'day',
    }


def test_short_numeric_replies_use_the_prompt():
    assert extract('5', 'years.experience') == {'years.experience': 5}
    assert extract('90000', 'pay.minimum_annual_usd') == {'pay.minimum_annual_usd': 90000}
    assert extract('2030-03-14', 'start_date') == {'start_date': '2030-03-14'}
    assert extract('100', 'picks') == {'picks': 100}


def test_eligibility_is_scoped_to_the_us_and_both_timeframes():
    assert extract("I'm not authorized to work in Canada.") == {}
    assert extract("I don't need sponsorship, but I will next year.") == {}
    assert extract("I need sponsorship in Canada.") == {}
    assert extract("I'm not authorized to work in the US.") == {'authorized': False}


def test_employer_requirements_and_previous_roles_are_not_personal_preferences():
    assert extract('My employer requires a masters degree and active secret clearance.', 'degree.held') == {}
    assert extract('I worked as a full-time QA engineer in Seattle. I now want remote roles only.') == {
        'work_modes': ['remote']}


def test_corrections_replace_only_the_relevant_detail():
    assert extract("I want hybrid in Seattle actually no make that Boston. My floor is 85k, scratch that 95k.") == {
        'locations.tiers': [['boston_ma']], 'work_modes': ['hybrid'], 'pay.minimum_annual_usd': 95000,
    }
    assert extract("I can't move. Correction, I can relocate.") == {'willing_to_relocate': True}
    assert extract("I want junior QA jobs I live in Miami my phone is 3055550100 no clearance") == {
        'levels.keep': ['entry_level'], 'families.wanted': ['qa_test_engineer'],
        'city': 'Miami', 'phone': '3055550100', 'clearance.held': 'none',
    }


def test_future_sponsorship_must_be_explicit():
    assert extract("I don't need sponsorship now but I will need sponsorship later") == {
        'work_authorization.needs_sponsorship': True,
    }
    assert not extract("I don't need sponsorship now but that might change")
    assert not extract("I don't need sponsorship now, but if I will need sponsorship later I'll tell you.")


def test_speech_boundaries_preserve_uncertainty_and_history():
    for sentence in [
        "I'm not sure if I need sponsorship.", "Maybe I need sponsorship.",
        "I'm not sure I can relocate", "I don't think I'm authorized to work in the US",
        "I am a senior engineer",
    ]:
        assert not extract(sentence)
    assert extract('Experience I work in systems.') == {'experience_summary': 'I work in systems'}
    assert extract('I want an account executive job.') == {'families.wanted': ['account_executive']}
    assert extract('I want hybrid in Austin. I live in Chicago actually make that Denver') == {
        'city': 'Denver', 'locations.tiers': [['austin_tx']], 'work_modes': ['hybrid'],
    }


def test_dictated_contact_boundaries_and_irregular_digit_groups():
    assert extract('I live in Tampa pat dot lee at example dot org and my number is 81 35550124') == {
        'city': 'Tampa', 'email': 'pat.lee@example.org', 'phone': '8135550124',
    }
    assert extract('Call me at eight one three five five five oh one two four.') == {'phone': '8135550124'}
    assert not extract('My number is eight one three five five five.')
    assert not extract('I work at example.org.').get('email')


def test_asr_breaks_and_commas_preserve_ranking_pay_and_dates():
    assert extract('Hybrid in Austin, then Chicago, then Denver.')['locations.tiers'] == [
        ['austin_tx'], ['chicago_il'], ['denver_co']]
    assert extract('Minimum pay one hundred and thirty five thousand dollars.') == {'pay.minimum_annual_usd': 135000}
    assert extract('Minimum pay $95,000. Actually, make that. $105,000.') == {'pay.minimum_annual_usd': 105000}
    assert extract('I can start. May 2, 2030. I need two-weeks notice.') == {
        'start_date': '2030-05-02', 'notice_period': '2 weeks'}


def test_rank_correction_retains_other_tiers_and_ignores_clients_locations():
    reply = ('My client in Miami wants a designer. Austin first, then Denver. '
             'Make my second choice Chicago.')
    assert extract(reply)['locations.tiers'] == [['austin_tx'], ['chicago_il']]
    assert extract('Remote US, or hybrid in Denver same priority.')['locations.tiers'] == [
        ['remote_us', 'denver_co']]


def test_clearance_requirements_and_willingness_are_separate_from_current_status():
    reply = ('The job requires US citizenship, an active secret clearance. '
             'I have no clearance. I am willing to obtain a higher clearance.')
    assert extract(reply) == {'clearance.held': 'none', 'clearance.will_obtain': True}


def test_asr_hyphen_before_another_label_preserves_the_phone():
    assert extract('My number is 312-555-0102-email-pat-at-example.org')['phone'] == '3125550102'

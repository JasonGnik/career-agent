"""Labeling-card snapshot extraction against real stored posting excerpts."""
import json
from pathlib import Path

from career_agent.finder.snapshot import apply_posting_details, build_snapshot


def test_review_leads_with_first_target_city_and_keeps_other_locations():
    posting = {'location': 'Atlanta; Chicago Heights; Chicago, IL; Boston; United States'}
    assert apply_posting_details(posting, ['New York', 'Chicago', 'Boston'])[0] == (
        'Chicago, IL; Atlanta; Chicago Heights; Boston; United States')
    assert apply_posting_details(posting, ['Dallas'])[0] == posting['location']


FIXTURES = json.loads((Path(__file__).parent / 'fixtures/finder/label_snapshots.json').read_text())
BY_NAME = {row['name']: row for row in FIXTURES}


def snap(name):
    return build_snapshot(BY_NAME[name])


def test_stored_hourly_six_figure_does_not_show_hour_unit():
    card = snap('doordash_tam')
    assert 'hour' not in card['pay'].casefold()
    assert '136,000' in card['pay'] and '200,000' in card['pay']
    assert card['pay_note'] and 'period' in card['pay_note'].casefold()


def test_stored_monthly_six_figure_does_not_show_month_unit():
    card = snap('formic_se')
    assert 'month' not in card['pay'].casefold()
    assert '115,000' in card['pay'] and '155,000' in card['pay']
    assert card['pay_note'] and 'period' in card['pay_note'].casefold()


def test_legitimate_hourly_pay_keeps_the_hour_unit():
    card = snap('pear_hourly')
    assert card['pay'] == '$30–$50 per hour'
    assert card['pay_note'] is None


def test_extracts_pay_from_description_when_salary_field_is_missing():
    box = snap('box_csm')
    assert box['pay'] == '$78,000–$125,000'
    coinflow = snap('coinflow_desc_pay')
    assert coinflow['pay'] == '$120,000–$160,000'
    # The posting states USD and a range after "annual base compensation".
    genpact = snap('genpact_range')
    assert '100,000' in genpact['pay'] and '125,000' in genpact['pay']


def test_prefers_chicago_or_illinois_range_over_other_cities():
    intercom = snap('intercom_chicago_pay')
    assert '135,300' in intercom['pay'] and '161,550' in intercom['pay']
    avanade = snap('avanade_illinois')
    assert '182,298' in avanade['pay'] and '216,479' in avanade['pay']
    # California and New York bands must not win.
    assert '194,114' not in avanade['pay'] and '207,618' not in avanade['pay']


def test_location_specific_ranges_without_chicago_are_not_listed_as_chicago_pay():
    card = snap('legence_other_cities_only')
    assert card['pay'] == 'Pay not listed for Chicago'
    assert '75,000' not in card['pay']


def test_pay_not_listed_when_the_posting_has_no_range():
    card = snap('coolbet_no_pay')
    assert card['pay'] == 'Pay not listed'


def test_trusted_annual_stored_salary_is_shown_with_year():
    card = snap('interpublic_tpm')
    assert card['pay'] == '$90,000–$105,000 per year'
    assert card['pay_note'] is None
    palantir = snap('palantir_fde')
    assert palantir['pay'] == '$135,000–$145,000 per year'


def test_experience_uses_stated_years_or_level_and_does_not_invent():
    palantir = snap('palantir_fde')
    assert 'new grad' in palantir['experience'].casefold()
    assert palantir['experience'] != 'Experience not listed'
    # Coolbet has no years or level wording.
    coolbet = snap('coolbet_no_pay')
    assert coolbet['experience'] == 'Experience not listed'


def test_duties_are_short_bullets_from_the_role_not_the_whole_posting():
    coolbet = snap('coolbet_no_pay')
    assert 2 <= len(coolbet['duties']) <= 4
    joined = ' '.join(coolbet['duties']).casefold()
    assert 'implement accounts' in joined or 'implement' in joined
    for bullet in coolbet['duties']:
        assert len(bullet) <= 161
    palantir = snap('palantir_fde')
    assert palantir['duties']
    # Company boilerplate should not be the only content.
    assert not all('world-changing company' in b.casefold() for b in palantir['duties'])


def test_requirements_and_education_come_from_the_posting():
    palantir = snap('palantir_fde')
    text = ' '.join([palantir['education'] or '', *palantir['required'], *palantir['preferred']]).casefold()
    assert 'degree' in text or 'computer science' in text
    assert palantir['education'] and 'degree' in palantir['education'].casefold()
    # Preferred vs required: Palantir lists the engineering degree as preferred.
    if palantir['preferred']:
        assert any('degree' in item.casefold() or 'computer science' in item.casefold()
                   for item in palantir['preferred'])


def test_snapshot_never_includes_finder_scores():
    card = snap('box_csm')
    blob = json.dumps(card).casefold()
    for word in ('overall', 'apply_ready', 'criteria_checks', 'mismatch'):
        assert word not in blob


def test_salary_range_is_kept_when_revenue_is_mentioned_nearby():
    card = build_snapshot({
        'title': 'Forward Deployed Engineer',
        'location': 'Chicago, IL',
        'salary': None,
        'description': 'Work with customer success and company revenue.\n\n'
                       'The base salary range for this role is $120,000 to $160,000 USD.',
    })
    assert card['pay'] == '$120,000–$160,000'


def test_hours_per_week_in_benefits_is_not_a_salary_period():
    card = build_snapshot({
        'title': 'Technical Account Manager',
        'location': 'Chicago, IL',
        'salary': 'USD 136000–200000 hour',
        'description': 'Sick time accrued at 1 hour for every 30 hours worked '
                       '(about 5.8 hours/month if working 40 hours/week).\n\n'
                       'The national base pay range for this position within the United States, '
                       'including Illinois and Colorado.\n$136,000 — $200,000 USD',
    })
    assert 'week' not in card['pay'].casefold()
    assert 'hour' not in card['pay'].casefold()
    assert '136,000' in card['pay'] and '200,000' in card['pay']
    assert card['pay_note'] and 'period' in card['pay_note'].casefold()


def test_staff_as_a_verb_is_not_a_seniority_level():
    card = build_snapshot({
        'title': 'Part-Time Implementation Specialist',
        'location': 'Chicago',
        'salary': 'USD 30–50 hour',
        'description': "What you'll do\n\n* Staff our booth and present at conferences.\n"
                       '* Help special education staff plan workshops.',
    })
    assert 'staff' not in card['experience'].casefold()


def test_pay_range_written_as_between_survives_contact_number_and_tenure_benefits():
    from career_agent.deck_answers import posting_salary

    contact = 'For accommodation, call 212-555-0189. Note the compensation policy.'
    assert build_snapshot({'description': contact})['pay'] == 'Pay not listed'
    job = {'description': (
        '1-4 years of engineering experience.\n'
        'The compensation range is between $108,000 and $149,000.\n'
        'PTO increases with 2+ years of tenure.\n' + contact)}
    assert build_snapshot(job)['pay'] == '$108,000–$149,000'
    assert posting_salary(job) == '$108,000–$149,000'
    assert build_snapshot(job)['experience'] == '1–4 years required'


def test_pay_ranges_preserve_thousands_and_hourly_cents():
    assert build_snapshot({'description': 'Salary between $105K and $127.5K'})['pay'] == '$105,000–$127,500'
    assert build_snapshot({'salary': 'USD 24.50–39.75 hour'})['pay'] == '$24.50–$39.75 per hour'

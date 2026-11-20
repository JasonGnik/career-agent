"""Source contradictions from discovery review, using offline excerpts only."""
import hashlib
import pytest
from career_agent.harness import compensation_level_bands, discovery_checks, observed_experience_level, source_quality_holds, execute
from career_agent.models import Preferences
from career_agent.providers import BudgetStop
from career_agent.store import Store
from test_discovery import lead, run_agent, ScriptedModel
from support import discovery_item, read_test_pages


def checked(text, **fields):
    row = {**lead(), **fields}
    return {**row, 'content': text, 'description': text, 'read_status': 'page_checked'}


def test_explicit_compensation_bands_establish_seniority_without_years_inference():
    text = 'Minimum of 3+ years experience.\nBase Salary\nMid-level\nUS Residents:\nTier 1: 89,742 USD - 143,587 USD\nSenior-level\nUS Residents:\nTier 1: 118,981 USD - 190,369 USD\nBenefits & Perks\nRemote work.'
    page = checked(text)
    bands = compensation_level_bands(page)
    assert [b['level'] for b in bands] == ['mid_senior', 'mid_senior']
    assert all(b['quote'] in text for b in bands)
    assert observed_experience_level(page) == 'mid_senior'
    checks = discovery_checks(page, page, Preferences(experience_levels=['entry', 'associate']).model_dump())
    conflict = next(c for c in checks if c['filter'] == 'source_compensation_seniority')
    assert conflict['status'] == 'conflict' and conflict['evidence_quotes'] == [b['quote'] for b in bands]


@pytest.mark.parametrize('text', [
    'Requires 5+ years experience.\nBase Salary\n$150,000 - $300,000',
    'Collaborate with senior stakeholders.\nBase Salary\n$100,000 - $150,000',
    'Our senior-level customers lead AI deployment.\nBenefits\nGood compensation.',
    'Responsibilities\nSenior-level\n$100,000 USD\nBase Salary\nCompetitive',
])
def test_years_amounts_and_unrelated_seniority_mentions_do_not_create_bands(text):
    assert compensation_level_bands(checked(text)) == []


def test_mixed_entry_and_senior_compensation_is_not_an_entry_conflict():
    page = checked('Base Salary\nEntry-level\n$80,000 - $100,000\nSenior-level\n$140,000 - $180,000')
    checks = discovery_checks(page, page, Preferences(experience_levels=['entry']).model_dump())
    assert not any(c['filter'] == 'source_compensation_seniority' for c in checks)
    assert observed_experience_level(page) is None


def test_explicit_unnamed_partner_employer_requires_review():
    quote = 'This position is listed on behalf of a partner company, who manages all applications and next steps.'
    page = checked(quote+' Our partner is looking for an Application & AI Delivery Manager.')
    holds = source_quality_holds(page)
    assert holds[0]['rule'] == 'unnamed_hiring_employer' and holds[0]['quote'] == quote


@pytest.mark.parametrize('text', [
    'This position is listed on behalf of our client, Acme Corporation.',
    'This role is listed on behalf of a partner company named Acme.',
    'Work with a partner company on customer projects.',
])
def test_named_employer_and_ordinary_partner_mentions_do_not_trigger_unnamed_rule(text):
    assert source_quality_holds(checked(text)) == []


def test_work_location_in_person_statement_conflicting_with_remote_header_is_a_hold():
    quote = 'Example Labs works in person in San Francisco.'
    text = "Where You'll Work\nExample is a distributed company with global hubs. "+quote+' We host retreats twice yearly.\nCompensation\n$150,000.'
    holds = source_quality_holds(checked(text))
    assert holds == [{'rule': 'contradictory_workplace', 'reason': 'Remote header conflicts with an in-person statement in the work-location section; confirm whether it applies to this role.', 'quote': quote}]


@pytest.mark.parametrize('text', [
    "Where You'll Work\nOur team meets in person twice a year at optional retreats.",
    "Where You'll Work\nOur team works in person occasionally at customer sites.",
    "Where You'll Work\nRemote work with occasional onsite customer visits.",
    'About our customers\nTheir team works in person in San Francisco.',
])
def test_travel_optional_visits_and_other_teams_do_not_prove_a_workplace_conflict(text):
    assert source_quality_holds(checked(text)) == []


def test_source_hold_is_durable_even_if_model_tries_to_submit_it(tmp_path):
    row = lead(); row['content'] += ' This position is listed on behalf of a partner company, who manages all applications and next steps.'
    model = ScriptedModel([('search_jobs', {'query': 'PM'}), ('read_postings', {'source_ids': ['one']}),
        ('submit_jobs', {'jobs': [discovery_item(row)]}), BudgetStop('End offline run')])
    store, run, _ = run_agent(tmp_path, model, rows=[row], target=1)
    blocked = store.get('one', 'job', 'one')
    assert blocked['review_status'] == 'blocked' and blocked['review_origin'] == 'source_rule'
    assert blocked['review_evidence']['rule'] == 'unnamed_hiring_employer'
    assert blocked['review_evidence']['quote'] in row['content']
    assert not run['jobs'] and not run['rejections'] and run['goal']['held_for_review_count'] == 1


@pytest.mark.parametrize('same_posting', [True, False])
def test_discovery_upsert_preserves_review_notes_only_for_same_posting_hash(tmp_path, same_posting):
    row = lead(); page = read_test_pages([row])[0]
    digest = hashlib.sha256(page['content'].encode()).hexdigest()
    store = Store(tmp_path)
    notes = ['Confirmed remote eligibility with employer evidence.']
    store.put('one', 'job', 'one', {**row, 'first_seen_at': 'earlier', 'review_notes': notes,
        'posting_evidence': {'content_hash': digest if same_posting else 'old-content-hash'}})
    store.enqueue('one', {'mode': 'anthropic', 'source': 'web', 'max_results': 1})
    execute(store, store.claim(), ScriptedModel([('search_jobs', {'query': 'PM'}), ('read_postings', {'source_ids': ['one']}),
        ('submit_jobs', {'jobs': [discovery_item(row)]})]), source_loader=lambda *a: ([row], []), page_reader=read_test_pages)
    job = store.get('one', 'job', 'one')
    assert job['first_seen_at'] == 'earlier'
    assert job.get('review_notes') == (notes if same_posting else None)


def test_compensation_level_conflict_cannot_be_submitted_as_unknown(tmp_path):
    row = lead(); row['content'] += '\nBase Salary\nMid-level\n89,742 USD - 143,587 USD\nSenior-level\n118,981 USD - 190,369 USD\nBenefits\nRemote work.'
    model = ScriptedModel([('search_jobs', {'query': 'PM'}), ('read_postings', {'source_ids': ['one']}),
        ('submit_jobs', {'jobs': [{**discovery_item(row), 'experience_level': None}]}), BudgetStop('End offline run')])
    _, run, _ = run_agent(tmp_path, model, rows=[row], target=1, prefs={'experience_levels': ['entry', 'associate']})
    assert not run['jobs'] and 'source_compensation_seniority' in run['rejections'][0]['reason']

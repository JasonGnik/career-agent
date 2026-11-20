"""Role and uncertainty regressions from independent recruiter-report review."""
import pytest

from career_agent.research import validate_report
from career_agent.research_models import ResearchSubmission
from career_agent.research_sources import checked_source, source_id
from test_research import JOB, PERSON_URL, contact, row, run_research


@pytest.mark.parametrize('title', ['Head of Talent', 'Head, Talent', 'Director of Talent', 'VP Talent'])
def test_exact_cited_talent_leadership_is_relevant_without_claiming_vacancy_ownership(title):
    text = f'Jane Example is {title} at Acme Systems. This professional profile describes current workplace responsibilities and professional background.'
    person = contact(role=title, citations=[{'source_id': source_id(PERSON_URL), 'quote': text}])
    page = checked_source(row(PERSON_URL, text), text)
    result = validate_report(ResearchSubmission(contacts=[person]), 'recruiter', JOB, {page['id']: page})
    assert result['contacts'][0]['role'] == title
    assert result['contacts'][0]['role_assignment'] == 'not_confirmed'


@pytest.mark.parametrize('title', ['Head of Talent Development', 'Talent Marketing Specialist', 'Talent Show Coordinator'])
def test_talent_word_alone_does_not_establish_recruiting_relationship(title):
    text = f'Jane Example is {title} at Acme Systems. This professional profile describes current workplace responsibilities and professional background.'
    person = contact(role=title, citations=[{'source_id': source_id(PERSON_URL), 'quote': text}])
    page = checked_source(row(PERSON_URL, text), text)
    with pytest.raises(ValueError, match='recruiting'):
        validate_report(ResearchSubmission(contacts=[person]), 'recruiter', JOB, {page['id']: page})


def test_head_of_talent_still_needs_own_inspected_cited_profile():
    text = 'Jane Example is Head of Talent at Acme Systems. This professional profile describes current workplace responsibilities and professional background.'
    url = 'https://acme.example/team'
    page = checked_source(row(url, text), text)
    person = contact(role='Head of Talent', citations=[{'source_id': source_id(url), 'quote': text}])
    with pytest.raises(ValueError, match='Profile URL must be one'):
        validate_report(ResearchSubmission(contacts=[person]), 'recruiter', JOB, {page['id']: page})


def test_repair_retains_prior_source_warnings_and_merges_new_unknowns(tmp_path):
    text = 'Jane Example is Head of Talent at Acme Systems. This professional profile describes current workplace responsibilities and professional background.'
    valid = contact(role='Head of Talent', citations=[{'source_id': source_id(PERSON_URL), 'quote': text}])
    invalid = {**valid, 'role': 'Head of Talent (confirmed job recruiter)'}
    removed = 'BuiltIn marks the posting removed; current availability is unresolved.'
    ambiguous = 'The requisition identifier does not establish the same vacancy.'
    new_gap = 'This contact is not confirmed to own the vacancy.'
    _, result, model = run_research(tmp_path, 'recruiter', [
        ('search_sources', {'query': 'Acme Systems talent leadership'}),
        ('read_sources', {'source_ids': [source_id(PERSON_URL)]}),
        ('submit_research', {'contacts': [invalid], 'unknowns': [removed, ambiguous]}),
        ('submit_research', {'contacts': [valid], 'unknowns': [ambiguous, new_gap]}),
    ], rows=[row(PERSON_URL, text)])
    assert model.calls == 4 and result['status'] == 'completed'
    assert result['report']['contacts'][0]['role'] == 'Head of Talent'
    assert result['report']['unknowns'][:3] == [removed, ambiguous, new_gap]
    assert result['report']['unknowns'].count(ambiguous) == 1
    assert result['research_checkpoint']['report_gaps'] == [removed, ambiguous, new_gap]

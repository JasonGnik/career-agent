"""Work history is a bounded source for employer checks and explicit experience."""
import pytest

from career_agent.ats_schema import FormField, parse_posting
from career_agent.deck_answers import ApplyProfile, deck_evidence, refresh_profile_answers, work_answer
from career_agent.deck_offline import fixture_schema
from career_agent.profile_projection import project_application


def fact(key, value, *, source='resume', status='active'):
    return dict(key=key, value=value, id=key, source_kind=source, source_ref='doc',
                quote=str(value), confidence=1., status=status)


def field(label, **kwargs):
    return FormField(id='q', name='q', label=label, type='boolean', raw_type='boolean', required=True, **kwargs)


def answer(label, *rows, company='Acme, Inc.', previous=(), **kwargs):
    return work_answer(field(label, **kwargs), {'company': company}, ApplyProfile(previous_employers=previous),
                       deck_evidence(rows, project_application(rows)))


@pytest.mark.parametrize('label', [
    'Have you ever worked for Acme?',
    'Have you previously been employed by Acme (formerly Amber)?',
    'Are you a current or previous Acme employee?',
    'Have you worked at Acme or any of its entities; or by an agency representing Acme?',
    'Have you been employed by Acme or its affiliates?',
])
def test_employer_is_scoped_to_real_history(label):
    assert answer(label) is None
    assert answer(label, previous=['Acme Labs'], company='Elsewhere') is None
    result = answer(label, previous=['Acme Labs'])
    assert result.value == 'No'
    assert result.needs_review
    assert result.evidence[0]['source_ref'] == 'previous_employers'
    result = answer(label, fact('experience.a.company', 'Acme Corporation'), previous=['Other'])
    assert result.value == 'Yes'
    assert result.evidence[0]['quote'] == 'Acme Corporation'


def test_explicit_alias_and_ambiguous_context():
    label = 'Have you previously been employed by Acme (formerly Amber)?'
    assert answer(label, previous=['Amber']).value == 'Yes'
    assert answer(label, previous=['Amber'], section='Spouse') is None
    assert answer(label, previous=['Amber'], description='In the last year only.') is None
    assert answer(label, fact('experience.a.company', 'Amber', status='conflict'), previous=['Other']) is None
    assert answer(label, fact('experience.a.company', 'Amber', status='superseded'), previous=['Other']).value == 'No'
    assert answer('Have you previously applied or worked at Acme?', previous=['Amber']) is None
    assert answer('Have you worked at Acme in the last year?', previous=['Acme']) is None
    assert answer('Have you worked at Acme or by an agency representing Other?', previous=['Acme']) is None


def test_affiliation_requires_explicit_current_employer_relationship():
    employer = fact('application.current_company', 'Amber', source='user_edit')
    question = 'Are you currently employed by a client, partner, or competitor of Acme?'
    assert answer(question, employer) is None
    relationship = fact('stories.x.narrative', {'narrative': 'Amber is a partner of Acme.'}, source='interview')
    result = answer(question, employer, relationship)
    assert result.value == 'Yes'
    assert [row['id'] for row in result.evidence] == [employer['id'], relationship['id']]
    assert answer(question, employer, dict(relationship, value='Amber was a partner of Acme.')) is None
    assert answer(question, employer, dict(relationship, value='Amber is a client of Other.')) is None
    assert answer(question, dict(employer, value='Next company'), relationship) is None
    assert answer('Are you currently employed by Amber, a client of Acme?', previous=['Amber']) is None
    result = answer('Are you currently employed by Amber, a client of Acme?', employer)
    assert result.value == 'Yes'
    assert result.evidence[0]['id'] == employer['id']
    assert answer('Are you currently employed by Acme?', employer).value == 'No'
    assert answer('Have you previously worked at Acme?', employer) is None


@pytest.mark.parametrize(('label', 'key', 'value'), [
    ('Do you have experience with AWS?', 'skills.aws', 'Amazon Web Services'),
    ('Have you ever used Sentry before?', 'experience.a.bullet.a', 'Used Sentry to triage exceptions.'),
    ('Do you have experience working on IdP, HRIS, and/or ERP solutions?', 'experience.a.bullet.b',
     'Implemented HRIS solutions.'),
    ('Do you have experience within fintech, payments, crypto, stablecoins, or blockchain?', 'skill_evidence.crypto',
     {'description': 'I worked in fintech for a year.'}),
    ('Do you have hands-on experience building and deploying AI agents for customers in production environments?',
     'stories.a.narrative', {'action': 'I built and deployed AI agents in production for clients.'}),
    ('Do you actively lead PoVs or PoCs for customer evaluations?', 'stories.a.narrative',
     {'action': 'I lead PoCs for customer evaluations.'}),
    ('Do you have solutions engineering experience?', 'experience.a.title', 'Solutions Engineer'),
    ('Do you have experience as a sales solution engineer in a customer facing role at a technology company?',
     'stories.a.narrative', {'action': 'I worked as a customer-facing sales solution engineer at a technology company.'}),
])
def test_candidate_source_is_required_to_support_all_qualifiers(label, key, value):
    source = 'interview' if isinstance(value, dict) else 'resume'
    row = fact(key, value, source=source)
    result = answer(label, row)
    assert result.value == 'Yes'
    assert result.evidence[0]['id'] == row['id']
    assert result.evidence[0]['source_kind'] == source
    assert answer(label, dict(row, status='superseded')) is None
    assert answer(label, dict(row, confidence=.4)) is None
    assert answer(label, dict(row, source_kind='proposal')) is None


@pytest.mark.parametrize(('label', 'text'), [
    ('Do you have experience with AWS?', 'Used Azure instead of AWS.'),
    ('Do you have experience with AWS?', 'I have never used AWS.'),
    ('Have you ever used Sentry before?', 'Proposed a switch to Sentry.'),
    ('Do you have experience with AWS and Python?', 'Used AWS.'),
    ('Do you have production AI agents experience?', 'I built AI agents.'),
    ('Do you have hands-on experience building and deploying AI agents for customers in production environments?',
     'I built and deployed AI agents in a sandbox for customers.'),
    ('Do you actively lead PoVs or PoCs for customer evaluations?', 'I led PoCs for customer evaluations.'),
    ('Do you have sales engineering experience?', 'I built training for sales engineers.'),
    ('Do you have experience as a sales solution engineer in a customer facing role at a technology company?',
     'I managed a customer-facing sales solution engineer at a technology company.'),
    ('Do you have at least 5 years of AWS experience?', 'I used AWS.'),
    ('Do you have advanced AWS experience?', 'I used AWS.'),
])
def test_unconfirmed_experience_remains_unknown(label, text):
    assert answer(label, fact('experience.a.bullet.a', text)) is None


def test_refresh_recomputes_when_history_changes_and_respects_job_edits():
    form = fixture_schema(parse_posting('https://job-boards.greenhouse.io/example/jobs/1'))
    form.fields = [field('Have you previously worked for Acme?')]
    answers = {}

    def refresh(*history):
        cfg = ApplyProfile(previous_employers=list(history))
        refresh_profile_answers(form, {'company': 'Acme'}, answers, lambda: ({}, cfg, {}))
        return answers['q']['value']

    assert refresh('Elsewhere') == 'No'
    assert refresh('Acme') == 'Yes'
    assert refresh() is None
    answers['q'].update(source='job_answer', value='No')
    assert refresh('Acme') == 'No'


@pytest.mark.parametrize('disclaimer', [
    'Selected employment history', 'Prior positions have been omitted.',
    'Work history is partial', 'Additional roles available upon request',
])
def test_partial_document_cannot_support_absence(tmp_path, disclaimer):
    from career_agent.profile_facts import import_document, profile_facts
    from career_agent.store import Store

    store = Store(tmp_path)
    text = f'{disclaimer}\nEXPERIENCE\nRiver Labs | Data Analyst | 2018 - 2024\n'
    import_document(store, 'candidate', text.encode(), 'resume.txt', 'resume')
    rows = profile_facts(store, 'candidate')
    evidence = deck_evidence(rows, project_application(rows), store, 'candidate')
    def prior(company):
        return work_answer(field(f'Have you ever worked for {company}?'),
                           {'company': company}, ApplyProfile(), evidence)
    assert prior('River Labs').value == 'Yes'
    assert prior('Other Labs') is None


def test_absence_requires_dated_roles():
    employer = fact('experience.a.company', 'River Labs')
    start = fact('experience.a.start', '2020')
    question = 'Have you ever worked for Acme?'
    assert answer(question, employer, start) is None
    assert answer(question, employer, start, fact('experience.a.end', '2019')) is None
    assert answer(question, employer, start, fact('experience.a.end', '2024')).needs_review


@pytest.mark.parametrize('prompt', [
    'Has Acme ever employed you?',
    'Were you previously on the payroll of Acme?',
    'Did you work at Acme in the past?',
    'At any point, were you an employee of Acme?',
])
def test_same_employer_binding_for_review_and_approval(prompt):
    from career_agent.question_families import classify

    job = {'company': 'Acme'}
    standard = classify(field('Have you ever worked at Acme?'), job)
    assert classify(field(prompt), job).question_key == standard.question_key
    assert answer(prompt, company='Acme', previous=['Acme']).value == 'Yes'
    absent = answer(prompt, company='Acme', previous=['Northwind'])
    assert absent.value == 'No' and absent.needs_review and absent.evidence
    assert answer(prompt, company='Acme Labs', previous=['Northwind']) is None

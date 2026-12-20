import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from career_agent.finder import card_extract
from career_agent.finder.backlog import Backlog
from career_agent.finder.fit import evidence, grade, refresh_fit
from career_agent.finder.rule_profile import Profile
from career_agent.store import Store, now


POSTING = dict(title='Advisor', company='Sample',
               description="""Sample builds tools for hospital administrators.
Responsibilities: Lead deployments for hospitals and clinics.
What you'll bring:
Customer-facing experience, implementation, consulting, customer success and project management.
Bonus points:
Account management and SaaS.""")
SCOPE = 'sample'


def test_adjacent_experience_needs_evidence(tmp_path):
    store = Store(tmp_path)
    candidate = evidence(store, SCOPE, Profile(skills=[
        'Led hospital implementation and presented to hospital leadership',
        'Resolved issues during hospital implementation and led training for end users']))
    _, details = grade(POSTING, candidate)
    assert details['company_summary'] == 'Sample builds tools for hospital administrators.'
    assert details['role_summary'] == 'Lead deployments for hospitals and clinics.'
    assert [c['label'] for c in details['required_skills']] == [
        'Customer-facing', 'implementation', 'consulting', 'customer success', 'project management']
    assert all(c['status'] == 'matched' and 'hospital' in c['reason'] for c in details['required_skills'])
    assert [c['status'] for c in details['preferred_skills']] == ['gap', 'gap']
    owner = evidence(store, SCOPE, Profile(skills=['Managed client relationships for cloud-hosted software']))
    assert [c['status'] for c in grade(POSTING, owner)[1]['preferred_skills']] == ['matched', 'matched']


@pytest.fixture
def queue(tmp_path, monkeypatch):
    store = Store(tmp_path)
    Backlog(store, SCOPE)
    with store.db() as db:
        db.execute("""INSERT INTO finder_jobs(scope,run_id,canonical_url,company_key,route,posting,created_at,status)
                      VALUES (?,'test','url','sample','fixture',?,?,'new')""", (SCOPE, json.dumps(POSTING), now()))
    monkeypatch.setattr(card_extract, 'readiness', lambda *a, **kw: dict(ready=True, model_provider='anthropic'))
    return store


def test_one_call_across_races_and_reopens(queue, monkeypatch):
    calls = []

    def extract(*args):
        calls.append(args[2])
        return card_extract.Extraction(company_summary='Hospital software.', role_summary='Lead deployments.',
            required_skills=[dict(label='Implementation', quote='implementation', fact=999),
                             dict(label='Python', quote='consulting', fact=1)],
            preferred_skills=[dict(label='AWS', quote='AWS required', fact=1)])

    monkeypatch.setattr(card_extract, 'extract_card', extract)
    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(lambda _: card_extract.enrich_card(queue, SCOPE, 1), range(4))) == 1
    assert not card_extract.enrich_card(Store(queue.app_path.parent), SCOPE, 1)
    with queue.db() as db:
        data = json.loads(db.execute('SELECT assessment FROM finder_jobs').fetchone()[0])
    assert data['company_summary'] == 'Hospital software.'
    assert [(c['label'], c['status']) for c in data['required_skills']] == [('Implementation', 'gap')]
    assert [c['label'] for c in data['preferred_skills']] == ['Account management', 'SaaS']
    candidate = evidence(queue, SCOPE, Profile(skills=['Software implementation']))
    refresh_fit(queue, SCOPE, 'default', candidate)
    with queue.db() as db:
        data = json.loads(db.execute('SELECT assessment FROM finder_jobs').fetchone()[0])
    assert data['required_skills'][0]['status'] == 'matched'
    assert data['role_summary'] == 'Lead deployments.'
    assert len(calls) == 1


def test_disabled_then_provider_failure_uses_local_card(queue, monkeypatch):
    calls = []

    def fail(*args):
        calls.append(True)
        raise RuntimeError()

    monkeypatch.setattr(card_extract, 'extract_card', fail)
    refresh_fit(queue, SCOPE, 'default', evidence(queue, SCOPE))
    with monkeypatch.context() as patch:
        patch.setattr(card_extract, 'readiness', lambda *a, **kw: dict(ready=False))
        assert not card_extract.enrich_card(queue, SCOPE, 1)
        assert not calls
    for _ in range(2):
        assert not card_extract.enrich_card(queue, SCOPE, 1)
    assert len(calls) == 1
    with queue.db() as db:
        assert 'Sample builds tools' in db.execute('SELECT assessment FROM finder_jobs').fetchone()[0]


def test_model_cannot_assign_score_or_infer_saas_from_implementation(tmp_path):
    candidate = evidence(Store(tmp_path), SCOPE, Profile(skills=['Hospital implementation']))
    cached = dict(fit_key=candidate.key, score=100,
                  required_skills=[dict(label='SaaS', status='matched', reason='Hospital implementation')])
    score, data = grade(dict(title='Advisor', description='Required: SaaS'), candidate, cached)
    assert data['required_skills'][0]['status'] == 'gap'
    assert score == 17


def test_background_summaries_preserve_complete_sentences_and_skip_offline(queue, monkeypatch):
    company = 'Sample builds tools for hospital administrators who coordinate patient transfers between regional hospitals and local clinics.'
    role = 'Lead deployments for hospitals and clinics. ' + 'Coordinate training with clinical teams and support staff across multiple time zones while monitoring adoption and resolving issues.'
    monkeypatch.setattr(card_extract, 'extract_card', lambda *args: card_extract.Extraction(
        company_summary=company, role_summary=role, required_skills=[], preferred_skills=[]))
    queue.put(SCOPE, 'apply_card', 'finder-1', dict(status='ready', offline=True))
    assert not card_extract.pending_summaries(queue)
    queue.put(SCOPE, 'apply_card', 'finder-1', dict(status='ready', offline=False))
    queue.put(SCOPE, 'card_extraction', 'url', dict(fit_key='old', company_summary='Sample builds…'))
    assert card_extract.pending_summaries(queue) == [(SCOPE, 1)]
    assert card_extract.enrich_card(queue, SCOPE, 1)
    assert not card_extract.pending_summaries(queue)
    with queue.db() as db:
        result = json.loads(db.execute('SELECT assessment FROM finder_jobs').fetchone()[0])
    assert result['company_summary'] == company
    assert result['role_summary'] == role


def test_invalid_extraction_gets_one_bounded_retry(monkeypatch):
    prompts = []
    def generate(*args):
        prompts.append(args[6])
        return dict(company_summary='Sample makes tools.', role_summary='Lead deployments.',
                    required_skills=[] if len(prompts) > 1 else [dict(fact='unknown')], preferred_skills=[])

    monkeypatch.setattr(card_extract, 'create_provider', lambda *args, **kwargs: object())
    monkeypatch.setattr(card_extract, 'structured_result', generate)
    result = card_extract.extract_card(None, SCOPE, 'run', POSTING, [])
    assert result.role_summary == 'Lead deployments.'
    assert len(prompts) == 2 and prompts[0] != prompts[1]

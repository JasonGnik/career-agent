from concurrent.futures import ThreadPoolExecutor

import pytest

from career_agent.apply_deck import decide, deck, enqueue_prep, execute_deck
from career_agent.autonomy import read_policy, save_policy
from career_agent.deck_browser import submit_enabled
from career_agent.deck_offline import fixture_schema, seed
from career_agent.finder.backlog import Backlog
from career_agent.store import Store
from career_agent.worker import tick


SCOPE = 'local-candidate'


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path / 'deck-offline')
    Backlog(store, SCOPE)
    seed(store, SCOPE)
    return store


def prepare(store, job=1, *, score=None, resume=None):
    with store.db() as db:
        if job != 1:
            url = f'https://job-boards.greenhouse.io/example/jobs/{job}'
            db.execute("""INSERT INTO finder_jobs(id,scope,run_id,canonical_url,company_key,route,posting,created_at,status)
                SELECT ?,scope,run_id,?,?,route,json_set(posting,'$.url',?,'$.employer_url',?),created_at,status
                FROM finder_jobs WHERE id=1""", (job, url, str(job), url, url))
        db.execute("UPDATE finder_jobs SET overall=? WHERE id=?", (score, job))

    def schema(posting):
        form = fixture_schema(posting)
        if resume is None:
            form.fields.pop()
        else:
            form.fields[1].required = resume == 'required'
        return form

    enqueue_prep(store, SCOPE, job)
    return execute_deck(store, store.claim(), reader=schema)


def test_worker_uses_dry_run_without_submission_permission(store):
    prepare(store)
    assert read_policy(store, SCOPE) == dict(autonomy_level='approve_every', daily_apply_cap=10)
    assert not tick(store)[0]
    save_policy(store, SCOPE, daily_apply_cap=2, autonomy_level='auto_ready')
    store = Store(store.app_path.parent)
    assert read_policy(store, SCOPE) == dict(autonomy_level='auto_ready', daily_apply_cap=2)
    assert not submit_enabled()
    assert tick(store)[0]

    def dry_run(*args, authorized, **kwargs):
        assert not authorized
        return dict(status='dry_run_filled', submit_clicked=False)

    result = execute_deck(store, store.claim(), filler=dry_run)
    assert result['status'] == 'dry_run_filled'
    assert not result['authorized_submit']
    assert not store.get(SCOPE, 'application', 'finder-1').get('submitted_at')
    assert not tick(store)[0]


@pytest.mark.parametrize('mode', ['auto_ready', 'auto_threshold'])
def test_worker_leaves_open_questions_for_review(store, mode):
    assert prepare(store, 1, score=99, resume='required')['status'] == 'needs_you'
    assert prepare(store, 2, score=99, resume='optional')['status'] == 'ready'
    prepare(store, 3, score=60)
    save_policy(store, SCOPE, daily_apply_cap=2, autonomy_level=mode)
    assert tick(store)[0]
    assert store.claim()['payload']['finder_id'] == 3
    assert not tick(store)[0]
    assert store.get(SCOPE, 'apply_card', 'finder-1')['status'] == 'needs_you'
    assert store.get(SCOPE, 'apply_card', 'finder-2')['status'] == 'ready'


def test_threshold_requires_a_score_and_observes_finder_criteria(store):
    prepare(store, 1)
    prepare(store, 2, score=89)
    store.put(SCOPE, 'settings', 'finder_criteria', {'criteria': {'enabled_routes': ['freehire_search'],
                                                                 'apply_threshold': 90}})
    save_policy(store, SCOPE, daily_apply_cap=1, autonomy_level='auto_threshold')
    assert not tick(store)[0]
    assert [card['finder_id'] for card in deck(store, SCOPE)['cards']] == [2, 1]
    save_policy(store, SCOPE, daily_apply_cap=1, autonomy_level='auto_ready')
    assert tick(store)[0]
    assert store.claim()['payload']['finder_id'] == 2


def test_cap_uses_tracker_day_and_releases_at_local_midnight(store, monkeypatch):
    card = prepare(store)
    save_policy(store, SCOPE, daily_apply_cap=1, autonomy_level='auto_ready')
    store.put(SCOPE, 'application', 'prior', {'status': 'interview', 'submitted_at': '2026-12-11T23:55:00+00:00'})
    store.put(SCOPE, 'application', 'draft', {'status': 'dry_run_filled', 'updated_at': '2026-12-12T06:00:00+00:00'})
    monkeypatch.setattr('career_agent.autonomy.now', lambda: '2026-12-12T05:59:59+00:00')
    monkeypatch.setattr('career_agent.apply_deck.submit_enabled', lambda: True)
    with pytest.raises(ValueError, match='cap reached'):
        decide(store, SCOPE, 1, action='accept', version=card['version'], live=True)
    assert not tick(store)[0]
    assert store.claim() is None
    monkeypatch.setattr('career_agent.autonomy.now', lambda: '2026-12-12T06:00:00+00:00')
    assert tick(store)[0]
    assert store.claim()['payload']['finder_id'] == 1


def test_two_approvals_cannot_claim_the_last_slot(store, monkeypatch):
    cards = [prepare(store, i) for i in (1, 2)]
    save_policy(store, SCOPE, daily_apply_cap=1, autonomy_level='auto_ready')
    monkeypatch.setattr('career_agent.apply_deck.submit_enabled', lambda: True)

    def approve(card):
        try:
            return decide(store, SCOPE, card['finder_id'], action='accept', version=card['version'],
                          live=True, automatic=card['finder_id'] == 1)['status']
        except ValueError as exc:
            assert 'cap reached' in str(exc)
            return 'blocked'

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(approve, cards)) == ['blocked', 'filling']
    assert store.claim()['payload']['stage'] == 'fill'
    assert store.claim() is None


def test_switching_back_to_manual_before_execution_returns_card_to_review(store):
    prepare(store)
    save_policy(store, SCOPE, daily_apply_cap=1, autonomy_level='auto_ready')
    assert tick(store)[0]
    save_policy(store, SCOPE, daily_apply_cap=1, autonomy_level='approve_every')
    result = execute_deck(store, store.claim(), filler=lambda *args, **kwargs: pytest.fail('Unexpected browser fill'))
    assert result['status'] == 'ready'
    assert not result['authorized_submit'] and not result['accepted_at']
    assert not tick(store)[0]


def test_weekly_interview_sets_default_daily_application_cap(store):
    store.put(SCOPE, 'settings', 'finder_profile', {'profile_version': '1.0.0'})
    store.put(SCOPE, 'settings', 'weekly_target', {'limit': 400, 'period': 'week'})
    assert read_policy(store, SCOPE)['daily_apply_cap'] == 58
    save_policy(store, SCOPE, daily_apply_cap=11, autonomy_level='approve_every')
    assert read_policy(store, SCOPE)['daily_apply_cap'] == 11


def test_real_submission_requires_deliberate_card_approval(store, monkeypatch):
    from career_agent.autonomy import require_dispatch

    card = prepare(store)
    save_policy(store, SCOPE, daily_apply_cap=2, autonomy_level='auto_ready')
    monkeypatch.setattr('career_agent.autonomy.submit_enabled', lambda root: True)
    assert not tick(store)[0]
    assert store.get(SCOPE, 'apply_card', 'finder-1')['status'] == 'ready'
    with pytest.raises(ValueError, match='Use Apply'):
        require_dispatch(store, SCOPE, dict(card, automatic=True, authorized_submit=True))


def test_real_submission_is_disabled_for_scratch_workspace(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from career_agent.api import create_app
    from career_agent.submission_mode import APPROVAL_MARKER

    monkeypatch.delenv('CAREER_ALLOW_SUBMIT', raising=False)
    monkeypatch.setenv('CAREER_CONFIG_ENV_ONLY', '1')
    client = TestClient(create_app(tmp_path))
    settings = client.get('/settings').json()
    assert settings['submit_enabled'] is settings['submit_switch_available'] is False
    assert client.put('/settings/submission', json={'enabled': False}).status_code == 409
    assert not (tmp_path / APPROVAL_MARKER).exists()


def test_missing_workday_account_requires_manual_approval(store):
    from career_agent.workday_offline import seed_workday

    seed_workday(store, SCOPE)
    enqueue_prep(store, SCOPE, 2, offline=True)
    assert execute_deck(store, store.claim())['status'] == 'ready'
    save_policy(store, SCOPE, daily_apply_cap=1, autonomy_level='auto_ready')
    assert not tick(store)[0]
    assert store.claim() is None
    assert not (store.app_path.parent / 'private/workday-accounts.json').exists()


@pytest.mark.parametrize('blocker', [{'captcha': 'image_challenge'}, {'security_code': 'requested'}])
def test_worker_never_approves_a_challenged_card(store, blocker):
    card = prepare(store)
    store.put(SCOPE, 'apply_card', 'finder-1', {**card, **blocker})
    save_policy(store, SCOPE, daily_apply_cap=1, autonomy_level='auto_ready')
    assert not tick(store)[0]
    assert store.claim() is None


def test_interrupted_workday_dispatch_holds_the_daily_slot(store, monkeypatch):
    card = prepare(store)
    prepare(store, 2)
    save_policy(store, SCOPE, daily_apply_cap=1, autonomy_level='auto_ready')
    monkeypatch.setattr('career_agent.apply_deck.submit_enabled', lambda: True)
    filling = decide(store, SCOPE, 1, action='accept', version=card['version'], live=True)
    filling['form']['ats'] = 'workday'
    store.put(SCOPE, 'apply_card', 'finder-1', filling)
    assert store.claim()['payload']['stage'] == 'fill'
    store.recover()
    assert store.get(SCOPE, 'application', 'finder-1')['status'] == 'submission_unconfirmed'
    assert not tick(store)[0]


def test_policy_endpoint_persists_and_rejects_unrecognized_permissions(tmp_path):
    from fastapi.testclient import TestClient
    from career_agent.api import create_app

    client = TestClient(create_app(tmp_path))
    policy = dict(daily_apply_cap=0, autonomy_level='auto_threshold')
    assert client.put('/profile/autonomy', json=policy).json() == policy
    for changes in [dict(daily_apply_cap=-1), dict(autonomy_level='always'), dict(submit_enabled=True)]:
        assert client.put('/profile/autonomy', json={**policy, **changes}).status_code == 422
    assert TestClient(create_app(tmp_path)).get('/profile/onboarding').json()['policy'] == policy


@pytest.mark.parametrize('mode', ['auto_ready', 'auto_threshold'])
def test_enabling_submission_only_authorizes_the_newly_approved_card(store, monkeypatch, mode):
    prior = prepare(store, 1, score=99)
    decide(store, SCOPE, 1, action='accept', version=prior['version'])
    result = execute_deck(store, store.claim(), filler=lambda *args, **kwargs:
                          dict(status='dry_run_filled', submit_clicked=False))
    assert result['status'] == 'dry_run_filled'
    prepare(store, 2, score=99)
    chosen = prepare(store, 3, score=99)
    save_policy(store, SCOPE, daily_apply_cap=10, autonomy_level=mode)
    monkeypatch.setattr('career_agent.autonomy.submit_enabled', lambda root: True)
    monkeypatch.setattr('career_agent.apply_deck.submit_enabled', lambda: True)

    assert not tick(store, recover=True)[0]
    assert store.claim() is None
    with pytest.raises(ValueError, match='Submit mode changed'):
        decide(store, SCOPE, 3, action='accept', version=chosen['version'], live=False)
    decide(store, SCOPE, 3, action='accept', version=chosen['version'], live=True)
    assert store.claim()['payload']['finder_id'] == 3
    assert store.claim() is None
    assert store.get(SCOPE, 'apply_card', 'finder-3')['authorized_submit']
    for job, status in [(1, 'dry_run_filled'), (2, 'ready')]:
        card = store.get(SCOPE, 'apply_card', f'finder-{job}')
        assert card['status'] == status
        assert not card.get('authorized_submit')
    assert not store.all(SCOPE, 'submission_attempt')

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from threading import Barrier

import httpx
import pytest

from career_agent.apply_deck import queue_weekly_jobs
from career_agent.finder.backlog import Backlog
from career_agent.store import Store, now

SCOPE = 'local-candidate'
SUNDAY = date(2026, 12, 13)


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path)
    Backlog(store, SCOPE)
    return store


def add(db, job_id, *, day=SUNDAY, score=None, run='old', status='new', verified=False):
    url = f'https://job-boards.greenhouse.io/acme/jobs/{job_id}'
    job = dict(company='Acme', url=url, title='Engineer', posted_at=day.isoformat(), detail_verified=verified)
    db.execute("""INSERT INTO finder_jobs
        (id,scope,run_id,canonical_url,employer_key,company_key,route,posting,overall,created_at,status)
        VALUES (?,?,?,?,?,'acme','public',?,?,?,?)""",
        (job_id, SCOPE, run, url, url, json.dumps(job), score, now(), status))


def test_across_runs_before_checks_and_cap(store):
    with store.db() as db:
        add(db, 1, day=SUNDAY - timedelta(days=1), score=100, status='saved')
        add(db, 2, score=30, run='latest')
        add(db, 3, score=80)
        add(db, 4, score=90)
        add(db, 5, score=99, status='skipped')
        add(db, 6, score=97)
        add(db, 7, score=98)
        add(db, 8)
        add(db, 9)
        db.execute('UPDATE finder_jobs SET employer_key=(SELECT employer_key FROM finder_jobs WHERE id=8) WHERE id=9')
        add(db, 10, score=95)
    store.put(SCOPE, 'eval_label', '6', dict(job_id=6, label='no'))
    prepared = store.put(SCOPE, 'apply_card', 'finder-7', dict(finder_id=7, status='ready', answers={'q':'kept'}))
    checked = []

    def verify(job_id):
        checked.append(job_id)
        if job_id == 10:
            raise TimeoutError
        return {4: None, 3: False}.get(job_id, True)

    result = queue_weekly_jobs(store, SCOPE, as_of=SUNDAY, verify_live=verify)
    assert result == {'total': 6, 'picked': [1, 2, 8]}
    assert checked == [1, 10, 4, 3, 2, 8]
    assert store.get(SCOPE, 'apply_card', 'finder-7')['answers'] == prepared['answers']
    assert [store.claim()['payload']['finder_id'] for _ in range(3)] == [1, 2, 8]
    assert store.claim() is None


def test_concurrent_cap_persists_until_monday(store, tmp_path):
    with store.db() as db:
        for i in range(1, 105):
            add(db, i, run=str(i % 2))
    start = Barrier(2, timeout=5)

    def compete(other):
        def verify(job_id):
            if job_id == 1:
                start.wait()
            return True
        return queue_weekly_jobs(other, SCOPE, as_of=SUNDAY, verify_live=verify)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(compete, [store, Store(tmp_path)]))
    assert sorted(i for result in results for i in result['picked']) == list(range(1, 101))
    assert len(store.runs(SCOPE)) == 100
    restarted = Store(tmp_path)
    assert queue_weekly_jobs(restarted, SCOPE, as_of=SUNDAY, verify_live=lambda _: pytest.fail()) == {
        'total': 4, 'picked': []}
    assert queue_weekly_jobs(restarted, SCOPE, as_of=SUNDAY + timedelta(days=1), verify_live=lambda _: True) == {
        'total': 4, 'picked': [101, 102, 103, 104]}


@pytest.mark.parametrize('count', [1, 100])
def test_sunday_verification_cannot_queue_after_monday_request(store, monkeypatch, count):
    from career_agent import apply_deck, deck_freshness

    day = SUNDAY
    monkeypatch.setattr(apply_deck, 'chicago_today', lambda: day)
    monkeypatch.setattr(apply_deck, 'now', lambda: f'{day}T06:00:00Z')
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '1')
    with store.db() as db:
        add(db, 101, status='saved')
    monday_picks = []

    def verify(client, url):
        nonlocal day
        if day != SUNDAY:
            return False
        day += timedelta(days=1)
        with store.db() as db:
            for i in range(1, count + 1):
                add(db, i, status='saved', run='monday', verified=True)
        monday_picks.extend(apply_deck.queue_found_jobs(store, SCOPE, run_id='monday')['picked'])
        return True

    monkeypatch.setattr(deck_freshness, 'posting_live', verify)
    sunday = apply_deck.queue_found_jobs(store, SCOPE)
    assert sorted(monday_picks) == list(range(1, count + 1))
    assert sunday['picked'] == []
    assert len(store.runs(SCOPE)) == count
    assert store.get(SCOPE, 'apply_card', 'finder-101') is None


@pytest.mark.parametrize('target, initial, final', [(1, 1, 101), (100, 2, 100)])
def test_finder_and_deck_share_capacity_and_require_open_backlog(store, monkeypatch, target, initial, final):
    from fastapi.testclient import TestClient
    from career_agent.api import create_app
    from career_agent.finder import queue
    from career_agent.finder.criteria import Criteria

    class ChicagoSunday(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 14, 2, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr('career_agent.review_capacity.datetime', ChicagoSunday)
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '1')
    with store.db() as db:
        for i in range(1, 102):
            add(db, i, day=SUNDAY - timedelta(days=1), verified=True)
        payload = dict(agent='finder', criteria=Criteria(enabled_routes=[]).model_dump(), summary='')
        db.execute("INSERT INTO runs VALUES ('current',?,'queued',?,?)", (SCOPE, json.dumps(payload), now()))

    def discover(store, scope, run_id, criteria):
        with store.db() as db:
            add(db, 102, run=run_id, verified=True, score=95)
        return [], {'stop_reason': 'target_reached'}

    open_ids = {1}
    checked = []

    def send(client, request, **kwargs):
        job_id = int(request.url.path.split('/')[-1])
        checked.append(job_id)
        code = 200 if job_id in open_ids else 404 if job_id == 2 else 503
        return httpx.Response(code, json={'id': job_id, 'title':'Engineer'}, request=request)

    monkeypatch.setattr(queue, 'run_live', discover)
    monkeypatch.setattr(httpx.Client, 'send', send)
    client = TestClient(create_app(store.app_path.parent))
    if target != 100:
        assert client.put('/apply-deck/weekly-target', json={'limit': target}).is_success
    queue.execute_finder(store, store.claim())
    assert store.get_run(SCOPE, 'current')['preparation'] == {'found': 102, 'picked': initial}
    assert checked == ([] if target == 1 else list(range(1, 102)))
    assert client.get('/apply-deck').json()['weekly'] == {
        'found': 102, 'picked': initial, 'limit': target, 'revision': 1 if target != 100 else 0, 'monday': '2026-12-07'}
    open_ids.update(range(3, 102))
    if final != target:
        assert client.put('/apply-deck/weekly-target', json={'limit': final}).is_success
    assert client.post('/apply-deck/prepare').json() == {'queued': final - initial}
    assert client.post('/apply-deck/prepare').json() == {'queued': 0}
    deck = client.get('/apply-deck').json()
    assert deck['weekly']['picked'] == final and deck['unprepared'] == 102 - final
    assert {card['finder_id'] for card in deck['cards']} == {1, 102, *range(3, final + 1)}
    assert client.post('/finder/jobs/101/feedback', json={'feedback': 'yes'}).json()['status'] == 'saved'
    assert len(client.get('/apply-deck').json()['cards']) == final


def legacy_run(db, job_id, stamp='2026-12-07T06:00:00+00:00', *, scope=SCOPE, **extra):
    payload = {'agent': 'apply_deck', 'stage': 'prepare', 'finder_id': job_id, 'offline': False, **extra}
    db.execute("INSERT INTO runs VALUES (hex(randomblob(16)),?,'completed',?,?)",
               (scope, json.dumps(payload), stamp))


def test_adopt_overflow_on_open_without_rewriting_history(store, tmp_path, monkeypatch):
    from career_agent import apply_deck

    monkeypatch.setattr(apply_deck, 'chicago_today', lambda: SUNDAY)
    with store.db() as db:
        for job_id in range(1, 1082):
            legacy_run(db, job_id)
        legacy_run(db, 1)
        db.execute("INSERT INTO weekly_picks VALUES (?, '2026-12-07', 1)", (SCOPE,))
        for job_id in range(1082, 1105):
            add(db, job_id, status='saved')
    answers = {'intro': {'value': 'Keep this edit'}}
    store.put(SCOPE, 'apply_card', 'finder-1', dict(finder_id=1, status='preparing',
                     answers=answers, job=dict(company='Acme', title='Engineer', url='https://example.org')))
    card = store.get(SCOPE, 'apply_card', 'finder-1')
    restarted = Store(tmp_path)
    assert apply_deck.deck(restarted, SCOPE)['weekly'] == {
        'monday': '2026-12-07', 'found': 1104, 'picked': 1081, 'limit': 100, 'revision': 0}
    assert queue_weekly_jobs(restarted, SCOPE, as_of=SUNDAY, verify_live=lambda _: pytest.fail()) == {
        'total': 23, 'picked': []}
    assert restarted.get(SCOPE, 'apply_card', 'finder-1') == card
    assert restarted.claim() is None


def test_first_online_prepare_only_in_chicago_week(store):
    with store.db() as db:
        for job_id in range(1, 99):
            legacy_run(db, job_id)
        legacy_run(db, 99, '2026-12-14T05:59:59Z')
        legacy_run(db, 99)
        legacy_run(db, 100, '2026-12-07T05:59:59Z')
        legacy_run(db, 100)
        legacy_run(db, 101, '2026-12-14T06:00:00Z')
        legacy_run(db, 102, offline=True)
        legacy_run(db, 103, scope='other')
        legacy_run(db, 104, stage='fill')
        legacy_run(db, 105, agent='draft_answers')
        legacy_run(db, 108)
        db.execute("INSERT INTO weekly_picks VALUES (?, '2026-11-30', 108)", (SCOPE,))
        add(db, 106)
        add(db, 107)
    assert queue_weekly_jobs(store, SCOPE, as_of=SUNDAY, verify_live=lambda _: True)['picked'] == [106]


def test_manual_yes_cannot_jump_queue_or_redraft(store, monkeypatch):
    from career_agent import apply_deck, deck_freshness

    monkeypatch.setattr(apply_deck, 'chicago_today', lambda: SUNDAY)
    monkeypatch.setattr(apply_deck, 'can_draft', lambda: True)
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '1')
    with store.db() as db:
        for job_id in range(1, 100):
            legacy_run(db, job_id)
        add(db, 100, verified=True, score=95)
        add(db, 101, score=80)
        add(db, 102, day=SUNDAY - timedelta(days=1), verified=True)
        add(db, 103)
        add(db, 99)
    store.put(SCOPE, 'apply_card', 'finder-99', dict(finder_id=99, status='preparing', prep_run_id='legacy'))
    store.put(SCOPE, 'apply_card', 'finder-103', dict(finder_id=103, status='ready', answers={'q': 'edited'}))
    checked = []

    def verify(client, url):
        checked.append(int(url.split('/')[-1]))
        return checked[-1] != 100

    monkeypatch.setattr(deck_freshness, 'posting_live', verify)
    backlog = Backlog(store, SCOPE)
    apply_deck.save_finder_job(backlog, 102, 'Save for later')
    apply_deck.save_finder_job(backlog, 103, None)
    apply_deck.save_finder_job(backlog, 99, None)
    assert checked == [100, 101]
    assert store.claim()['payload']['finder_id'] == 101
    assert store.claim() is None
    assert store.get(SCOPE, 'apply_card', 'finder-102') is None
    assert store.get(SCOPE, 'apply_card', 'finder-103')['answers'] == {'q': 'edited'}
    with store.db() as db:
        assert tuple(db.execute('SELECT status,note FROM finder_jobs WHERE id=102').fetchone()) == (
            'saved', 'Save for later')


@pytest.fixture
def client(store):
    from fastapi.testclient import TestClient
    from career_agent.api import create_app

    return TestClient(create_app(store.app_path.parent))


def test_weekly_target_is_strict_scoped_and_independent(store, client, tmp_path):
    from career_agent import apply_deck
    from career_agent.api import create_app
    from career_agent.finder.queue import saved_settings, stored_settings
    from fastapi.testclient import TestClient

    store.put(SCOPE, 'settings', 'finder_criteria', stored_settings(saved_settings(store, SCOPE)))
    store.put(SCOPE, 'settings', 'apply_policy', dict(daily_apply_cap=4, autonomy_level='approve_every'))
    settings = store.all(SCOPE, 'settings')
    before = client.get('/apply-deck').json()
    assert before['weekly']['limit'] == 100
    url = '/apply-deck/weekly-target'
    assert client.put(url, json={'limit': 501}).json() == {'limit': 501}
    assert client.get('/apply-deck/version').json()['version'] != before['version']
    for body in [{}, {'limit': 1, 'scope': 'other'}, *({'limit': x} for x in (0, -1, True, 1.0, 1.5, '1', None))]:
        assert client.put(url, json=body).status_code == 422
    assert client.get('/apply-deck').json()['weekly']['limit'] == 501
    assert TestClient(create_app(tmp_path)).get('/apply-deck').json()['weekly']['limit'] == 501
    assert apply_deck.deck(store, 'other')['weekly']['limit'] == 100
    assert apply_deck.deck(store, 'other')['weekly']['revision'] == 0
    for record in settings:
        assert store.get(SCOPE, 'settings', record['id']) == record


def test_lower_then_raise_shares_remaining_capacity(store, client, monkeypatch):
    from career_agent import apply_deck

    day = SUNDAY
    monkeypatch.setattr(apply_deck, 'chicago_today', lambda: day)
    monkeypatch.setattr("career_agent.deck_views.chicago_today", lambda: day)
    with store.db() as db:
        for i in range(1, 13):
            add(db, i, status='saved')
        db.execute("UPDATE finder_jobs SET route='fixture'")
        legacy_run(db, 1)
    url = '/apply-deck/weekly-target'
    assert client.put(url, json={'limit': 8}).is_success
    assert client.post('/apply-deck/prepare').json() == {'queued': 7}
    before = client.get('/apply-deck').json()
    runs = store.runs(SCOPE)
    assert client.put(url, json={'limit': 5}).is_success
    assert client.get('/apply-deck').json()['weekly'] == {
        'found': 12, 'picked': 8, 'limit': 5, 'revision': 2, 'monday': '2026-12-07'}
    assert client.post('/apply-deck/prepare').json() == {'queued': 0}
    assert client.post('/finder/jobs/9/feedback', json={'feedback': 'yes'}).is_success
    with pytest.raises(apply_deck.WeeklyLimit):
        apply_deck.enqueue_prep(store, SCOPE, 9)
    after = client.get('/apply-deck').json()['cards']
    for current, prior in zip(after, before['cards'], strict=True):
        assert current['job'].pop('rank_score') > current['job']['overall']
        assert prior['job'].pop('rank_score') is None
        assert current == prior
    assert store.runs(SCOPE) == runs
    assert client.put(url, json={'limit': 10}).is_success
    assert store.runs(SCOPE) == runs
    assert client.post('/apply-deck/prepare').json() == {'queued': 2}
    assert client.get('/apply-deck').json()['weekly']['picked'] == 10
    day += timedelta(days=1)
    assert client.get('/apply-deck').json()['weekly'] == {
        'found': 3, 'picked': 0, 'limit': 10, 'revision': 3, 'monday': '2026-12-14'}


def test_save_during_verification_changes_admission(store, client):
    from career_agent.apply_deck import enqueue_prep

    with store.db() as db:
        for i in range(1, 5):
            add(db, i)
    url = '/apply-deck/weekly-target'

    def verify(job_id):
        assert client.put(url, json={'limit': 1}).is_success
        enqueue_prep(store, SCOPE, 4, clock=lambda: SUNDAY)
        return True

    assert queue_weekly_jobs(store, SCOPE, as_of=SUNDAY, verify_live=verify)['picked'] == []
    assert len(store.runs(SCOPE)) == 1
    assert client.put(url, json={'limit': 2}).is_success
    start = Barrier(2, timeout=5)

    def compete(_):
        def check(job_id):
            if job_id == 1:
                start.wait()
            return True
        return queue_weekly_jobs(store, SCOPE, as_of=SUNDAY, verify_live=check)['picked']

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(compete, range(2))) == [[], [1]]
    assert len(store.runs(SCOPE)) == 2


def test_stale_target_cannot_raise_queue_capacity(store, client):
    with store.db() as db:
        for job_id in range(1, 5):
            add(db, job_id)
    url = '/apply-deck/weekly-target'
    initial = client.get('/apply-deck').json()['weekly']
    assert initial['limit'] == 100 and initial['revision'] == 0
    assert client.put(url, json={'limit': 1, 'revision': 0}).json() == {'limit': 1, 'revision': 1}
    assert client.put(url, json={'limit': 4, 'revision': 0}).status_code == 409
    assert client.get('/apply-deck').json()['weekly'] == dict(initial, limit=1, revision=1)
    assert queue_weekly_jobs(store, SCOPE, as_of=SUNDAY, verify_live=lambda _: True)['picked'] == [1]
    assert client.put(url, json={'limit': 4, 'revision': 1}).json() == {'limit': 4, 'revision': 2}


def test_legacy_target_writes_invalidate_editors_even_after_aba(store, client):
    store.put(SCOPE, 'settings', 'weekly_target', {'limit': 7})
    url = '/apply-deck/weekly-target'
    assert client.get('/apply-deck').json()['weekly']['revision'] == 0
    for revision, limit in enumerate([1, 7, 7], start=1):
        assert client.put(url, json={'limit': limit}).json() == {'limit': limit}
        assert client.get('/apply-deck').json()['weekly']['revision'] == revision
    assert client.put(url, json={'limit': 4, 'revision': 0}).status_code == 409
    for invalid in [None, True, -1, 3.0, '3']:
        assert client.put(url, json={'limit': 4, 'revision': invalid}).status_code == 422
    weekly = client.get('/apply-deck').json()['weekly']
    assert weekly['limit'] == 7 and weekly['revision'] == 3


def test_concurrent_target_edits_have_one_winner(client):
    start = Barrier(2, timeout=5)

    def save(limit):
        start.wait()
        return client.put('/apply-deck/weekly-target', json={'limit': limit, 'revision': 0})

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(save, [1, 4]))
    assert sorted(result.status_code for result in results) == [200, 409]
    weekly = client.get('/apply-deck').json()['weekly']
    assert weekly['limit'] == (1 if results[0].is_success else 4)
    assert weekly['revision'] == 1


def test_weekly_review_includes_low_and_unscored_picks_in_deck_order(store, monkeypatch):
    from career_agent import apply_deck

    monkeypatch.setattr(apply_deck, 'chicago_today', lambda: SUNDAY)
    for i, status, score in [(1, 'ready', 0), (2, 'needs_you', None), (3, 'ready', 100),
                             (4, 'submitted', 80), (5, 'ready', 95)]:
        if i != 5:
            with store.db() as db:
                legacy_run(db, i)
        job = dict(company='Acme', title='Engineer', url=f'https://example.org/{i}',
                   posted_at=SUNDAY.isoformat(), overall=score)
        store.put(SCOPE, 'apply_card', f'finder-{i}', dict(finder_id=i, status=status, job=job))
    snapshot = apply_deck.deck(store, SCOPE)
    assert snapshot['weekly_review_ids'] == [3, 1, 2]


def office(db, job_id, location='Austin, TX', **fields):
    add(db, job_id)
    db.execute("UPDATE finder_jobs SET posting=json_patch(posting,?) WHERE id=?",
               (json.dumps(dict(location=location, **fields)), job_id))


@pytest.mark.parametrize('history', ['feedback', 'label', 'applied', 'weekly', 'legacy', 'card', 'application'])
def test_weekly_filters_reposts_before_verification_but_keeps_another_office(store, history):
    with store.db() as db:
        office(db, 1, company='Acme Inc.', title='Sr. Nurse')
        office(db, 2, 'Austin, Texas', title='Senior Nurse (Reposted)')
        office(db, 3, 'Dallas, TX', title='Senior Nurse')
        db.execute("UPDATE finder_jobs SET status='saved',feedback='yes' WHERE id=3")
        if history == 'weekly':
            db.execute("INSERT INTO weekly_picks VALUES (?, '2026-11-30', 1)", (SCOPE,))
        elif history == 'legacy':
            legacy_run(db, 1, '2026-11-30T12:00:00Z')
        elif history == 'applied':
            db.execute("UPDATE finder_jobs SET status='applied' WHERE id=1")
        elif history == 'feedback':
            db.execute("UPDATE finder_jobs SET status='skipped',feedback='no' WHERE id=1")
    if history == 'label':
        store.put(SCOPE, 'eval_label', '1', dict(job_id=1, label='no'))
    elif history == 'card':
        store.put(SCOPE, 'apply_card', 'finder-1', dict(finder_id=1, status='ready'))
    elif history == 'application':
        store.put(SCOPE, 'application', 'external', dict(status='interview',
                  job=dict(company='Acme', title='Senior Nurse', location='Austin, TX')))
    checked = []
    result = queue_weekly_jobs(store, SCOPE, as_of=SUNDAY, verify_live=lambda i: checked.append(i) is None)
    assert checked == result['picked'] == [3]
    assert result['total'] == 1


def test_weekly_identity_ignores_foreign_and_offline_history_and_preserves_fallback(store):
    with store.db() as db:
        for i in range(1, 5):
            office(db, i)
        legacy_run(db, 1, scope='other')
        legacy_run(db, 2, offline=True)
        db.execute("INSERT INTO weekly_picks VALUES ('other','2026-11-30',3)")
    job = dict(company='Acme', title='Engineer', location='Austin, TX')
    store.put('other', 'application', 'external', dict(status='submitted', job=job))
    store.put(SCOPE, 'application', 'draft', dict(status='prepared', job=job))
    store.put(SCOPE, 'apply_card', 'demo', dict(offline=True, job=job))
    checked = []

    def verify(i):
        checked.append(i)
        return i != 1

    assert queue_weekly_jobs(store, SCOPE, as_of=SUNDAY, verify_live=verify)['picked'] == [2]
    assert checked == [1, 2]
    assert queue_weekly_jobs(store, SCOPE, as_of=SUNDAY + timedelta(days=1),
                             verify_live=lambda _: pytest.fail()) == {'total': 0, 'picked': []}


def test_weekly_known_alias_and_provider_survive_title_change(store):
    with store.db() as db:
        office(db, 1)
        office(db, 2, provider_id='board:42')
        office(db, 3, provider_id='other:42', location='Dallas, TX')
    store.put(SCOPE, 'application', 'external', dict(submitted_at='2026-11-01', status='withdrawn',
              job=dict(provider_id='board:42', source_aliases=[{'url': 'https://boards.greenhouse.io/acme/jobs/1?ref=x'}])))
    assert queue_weekly_jobs(store, SCOPE, as_of=SUNDAY, verify_live=lambda _: True)['picked'] == [3]


def test_weekly_rechecks_history_after_live_check(store):
    with store.db() as db:
        office(db, 1)
        office(db, 2)

    def verify(_):
        Backlog(store, SCOPE).mark(2, 'no', '', status='skipped')
        return True

    assert queue_weekly_jobs(store, SCOPE, as_of=SUNDAY, verify_live=verify)['picked'] == []
    assert store.claim() is None


def test_weekly_linked_application_blocks_repost_but_automatic_recheck_does_not(store):
    with store.db() as db:
        office(db, 1)
        office(db, 2)
        office(db, 3, 'Dallas, TX')
        office(db, 4, 'Dallas, TX')
        db.execute("UPDATE finder_jobs SET status='skipped',note='recheck: expired posting window' WHERE id=3")
    store.put(SCOPE, 'application', 'finder-1', dict(status='applied'))
    assert queue_weekly_jobs(store, SCOPE, as_of=SUNDAY, verify_live=lambda _: True)['picked'] == [4]


def test_weekly_partial_identity_and_different_specializations_stay_eligible(store):
    with store.db() as db:
        office(db, 1, 'Unknown', title='Chef')
        office(db, 2, 'Unknown', title='Chef')
        office(db, 3, 'Remote', title='C++ Developer (Remote)', company='示例')
        office(db, 4, 'Remote', title='Repost: C++ Developer', company='示例')
        office(db, 5, 'Remote', title='C# Developer', company='示例')
        db.execute("UPDATE finder_jobs SET status='applied' WHERE id IN (1,3)")
    assert queue_weekly_jobs(store, SCOPE, as_of=SUNDAY, verify_live=lambda _: True)['picked'] == [5, 2]


@pytest.mark.parametrize('path, eligible', [
    ('/careers/search/?utm_source=board', True),
    ('/jobs/search', True),
    ('/careers/search?jobId=42', False),
    ('/careers/search/42', False),
])
def test_weekly_distinguishes_shared_search_from_vacancy_links(store, path, eligible):
    url = 'https://example.test' + path
    with store.db() as db:
        office(db, 1, title='Chef', apply_url=url)
        office(db, 2, title='Accountant', apply_url=url)
        db.execute("UPDATE finder_jobs SET status='applied' WHERE id=1")
    result = queue_weekly_jobs(store, SCOPE, as_of=SUNDAY, verify_live=lambda _: True)
    assert result['picked'] == ([2] if eligible else [])


def test_weekly_workday_requisition_survives_locale_and_slug_changes_per_tenant(store):
    host = 'https://acme.wd1.myworkdayjobs.com'
    path = '/fr-CA/External/job/Austin/Head-Cook_JR42'
    with store.db() as db:
        office(db, 1, title='Chef', url=host + '/en-US/External/job/Austin/Chef_JR42')
        office(db, 2, title='Head Cook', url=host + path)
        office(db, 3, title='Cook', url='https://other.wd1.myworkdayjobs.com' + path)
        db.execute("UPDATE finder_jobs SET status='applied' WHERE id=1")
    assert queue_weekly_jobs(store, SCOPE, as_of=SUNDAY, verify_live=lambda _: True)['picked'] == [3]


def test_daily_pace_limits_repeat_searches_and_resets_at_chicago_midnight(store, monkeypatch):
    from career_agent import apply_deck

    today = SUNDAY - timedelta(days=1)
    monkeypatch.setattr(apply_deck, 'now', lambda: f'{today}T06:01:00Z')
    store.put(SCOPE, 'settings', 'weekly_target', {'limit': 7, 'period': 'day'})
    with store.db() as db:
        for i in range(1, 4):
            add(db, i, day=today)
    assert queue_weekly_jobs(store, SCOPE, as_of=today, verify_live=lambda _: True)['picked'] == [1]
    assert not queue_weekly_jobs(store, SCOPE, as_of=today, verify_live=lambda _: pytest.fail())['picked']
    today = SUNDAY
    assert queue_weekly_jobs(store, SCOPE, as_of=today, verify_live=lambda _: True)['picked'] == [2]


@pytest.mark.parametrize('pooled', [True, False])
def test_review_releases_intermediary_picks_and_only_marks_prior_applications(store, monkeypatch, pooled):
    from career_agent import apply_deck
    from career_agent.deck_views import summary
    from career_agent.finder.pool import replace_pool

    monkeypatch.setattr(apply_deck, 'chicago_today', lambda: SUNDAY)
    today = datetime.now(timezone.utc).date()
    for i, (name, description, status) in enumerate([
        ('Acme', 'Design services.', 'ready'),
        ('Acme, Inc.', 'Build tools.', 'needs_you'),
        ('Jobgether', '', 'ready'),
        ('Unknown', 'Listed on behalf of a partner company.', 'ready'),
        ('Other', '', 'ready'),
        ('Other', '', 'closed'),
        ('Jobgether', '', 'submitted'),
    ], 1):
        with store.db() as db:
            add(db, i, day=today - timedelta(days=12 - i), status='saved')
            db.execute("""UPDATE finder_jobs SET posting=json_set(posting,'$.company',?,'$.description',?)
                          WHERE id=?""", (name, description, i))
            db.execute("INSERT INTO weekly_picks VALUES (?, '2026-12-07', ?)", (SCOPE, i))
        store.put(SCOPE, 'apply_card', f'finder-{i}', dict(finder_id=i, status=status, version=1,
                  job=dict(company=name, title='Engineer', url=f'https://example.org/{i}')))
    if pooled:
        with store.db() as db:
            replace_pool(db, SCOPE, range(1, 8), 'latest')
    view = apply_deck.deck(store, SCOPE)
    assert view['weekly_review_ids'] == [5, 2, 1]
    assert view['weekly']['picked'] == (4 if pooled else 5)
    assert 7 in {row['finder_id'] for row in view['pipeline'] if row['status'] == 'submitted'}
    jobs = {c['finder_id']: c['job'] for c in summary(view)['cards']}
    assert 3 not in jobs and 4 not in jobs
    for job_id in (1, 2, 5):
        assert jobs[job_id]['company_history_tags'] == []
        assert not jobs[job_id]['duplicate_company']
    store.put(SCOPE, 'application', 'previous', dict(job={'company': 'Acme'}, status='interview'))
    jobs = {c['finder_id']: c['job'] for c in summary(apply_deck.deck(store, SCOPE))['cards']}
    for job_id in (1, 2):
        assert jobs[job_id]['company_history_tags'] == ['You’ve applied to this company 1 time']
        assert jobs[job_id]['duplicate_company']
    assert not jobs[5]['duplicate_company']
    with pytest.raises(ValueError, match='intermediary'):
        apply_deck.decide(store, SCOPE, 4, action='accept', version=1)


def test_clear_found_jobs_releases_slots_and_allows_rediscovery(store):
    from fastapi.testclient import TestClient
    from career_agent.api import create_app
    from career_agent.apply_deck import execute_deck
    from career_agent.review_capacity import chicago_today
    from career_agent.finder.criteria import JobRecord

    today = chicago_today()
    backlog = Backlog(store, SCOPE)
    client = TestClient(create_app(store.app_path.parent))

    def discover():
        ids = []
        for i in range(10):
            url = f'https://job-boards.greenhouse.io/acme/jobs/{i+1}'
            job = JobRecord(f'Company {i}', 'Engineer', 'Chicago, IL', url, today.isoformat(), 'Build tools.', 'public', '')
            ids.append(backlog.save('fresh', job, url, job.company, employer=dict(ats='greenhouse', employer_url=url)))
        return ids

    first = discover()
    assert sorted(queue_weekly_jobs(store, SCOPE, as_of=today, verify_live=lambda _: True)['picked']) == first
    assert client.get('/apply-deck').json()['clearable_count'] == 10
    assert client.delete('/finder/backlog').status_code == 422
    assert client.delete('/finder/backlog?confirmed_count=9').status_code == 409
    current = store.claim()
    claimed = store.claim()
    with store.db() as db:
        db.execute("INSERT INTO runs VALUES ('search',?,'running',?,?)", (SCOPE, json.dumps({'agent':'finder'}), now()))
    assert client.delete('/finder/backlog?confirmed_count=10').status_code == 409
    assert len(client.get('/apply-deck').json()['cards']) == 10
    store.finish(SCOPE, 'search', 'completed', {})
    results = []

    def read_form(posting):
        results.append(client.delete('/finder/backlog?confirmed_count=10').json())
        raise TimeoutError

    execute_deck(store, current, reader=read_form)
    assert results == [{'cleared': 10}]
    execute_deck(store, claimed)
    store.recover()
    assert store.claim() is None
    deck = client.get('/apply-deck').json()
    assert deck['weekly']['found'] == deck['weekly']['picked'] == 0
    assert deck['cards'] == deck['found_jobs'] == client.get('/finder/backlog').json() == []
    second = discover()
    assert min(second) > max(first)
    assert sorted(queue_weekly_jobs(store, SCOPE, as_of=today, verify_live=lambda _: True)['picked']) == second


def test_clear_cancels_drafts_and_releases_dry_runs_but_keeps_submissions(store):
    from career_agent.apply_deck import clear_found_jobs, transition
    from career_agent.finder.criteria import JobRecord

    backlog = Backlog(store, SCOPE)
    jobs = [JobRecord(f'Company {i}', 'Engineer', 'Chicago, IL', f'https://job-boards.greenhouse.io/acme/jobs/{i}',
                      SUNDAY.isoformat(), '', 'public', '') for i in range(1, 6)]
    for job, status in zip(jobs, ('ready', 'needs_you', 'needs_manual', 'dry_run_filled', 'submitted'), strict=True):
        i = backlog.save('first', job, job.url, job.company)
        with store.db() as db:
            transition(db, SCOPE, dict(finder_id=i, job=vars(job)), status,
                       accepted_at=now() if status not in ('ready', 'needs_you') else None,
                       authorized_submit=status == 'submitted')
    with store.db() as db:
        for run_id, state, payload in [
            ('draft', 'queued', dict(agent='draft_answers', finder_id=2, draft_run_id='retry')),
            ('retry', 'queued', dict(agent='writing')),
            ('writing', 'running', dict(agent='writing', job={'id': 'finder-3'})),
            ('other', 'queued', dict(agent='writing', job={'id': 'independent'})),
        ]:
            db.execute('INSERT INTO runs VALUES (?,?,?,?,?)', (run_id, SCOPE, state, json.dumps(payload), now()))
    history = store.all(SCOPE, 'application')
    assert clear_found_jobs(store, SCOPE, 'default', 4) == 4
    assert [card['status'] for card in store.all(SCOPE, 'apply_card')] == ['submitted']
    assert store.all(SCOPE, 'application') == history
    assert store.claim()['id'] == 'other'
    assert store.claim() is None
    assert store.get_run(SCOPE, 'writing')['status'] == 'interrupted'
    for job in jobs[:-1]:
        assert backlog.save('next', job, job.url, job.company) > 5
    assert backlog.save('next', jobs[-1], jobs[-1].url, jobs[-1].company) is None


def test_clear_preserves_history_other_searches_and_candidate_data(store):
    from fastapi.testclient import TestClient
    from career_agent.api import create_app
    from career_agent.finder.pool import replace_pool

    with store.db() as db:
        for i in range(1, 10):
            add(db, i, status={1: 'applied', 7: 'skipped', 8: 'saved'}.get(i, 'new'))
        db.execute("UPDATE finder_jobs SET search_id='other' WHERE id=2")
        db.execute("UPDATE finder_jobs SET scope='different' WHERE id=3")
        replace_pool(db, SCOPE, [8, 9], 'old')
        replace_pool(db, SCOPE, [2], 'other', 'other')
        db.execute("INSERT INTO runs VALUES ('old',?,'completed',?,?)", (SCOPE, json.dumps({'agent':'finder'}), now()))
    store.put(SCOPE, 'application', 'finder-4', {'status':'interview'})
    store.put(SCOPE, 'submission_attempt', 'finder-5', {'status':'unknown'})
    store.put(SCOPE, 'apply_card', 'finder-6', {'status':'needs_manual', 'accepted_at': now(), 'finder_id':6})
    store.put(SCOPE, 'apply_card', 'finder-8', {'status':'ready', 'finder_id':8})
    store.put(SCOPE, 'settings', 'interview', {'answers':['Keep this']})
    store.put(SCOPE, 'settings', 'finder_profile', {'target_roles': ['Engineer']})
    store.episode(SCOPE, 'voice/finder-4/example', 'motivation', {'answer': 'Keep this too.'}, agent='submitted_voice')
    voice = store.episodes(SCOPE, 'submitted_voice')
    protected = {kind: store.all(SCOPE, kind) for kind in ('application', 'submission_attempt', 'settings')}
    client = TestClient(create_app(store.app_path.parent))
    assert client.delete('/finder/backlog?confirmed_count=3').json() == {'cleared':3}
    assert client.get('/finder/runs/latest').json() is None
    with store.db() as db:
        assert {r[0] for r in db.execute('SELECT id FROM finder_jobs')} == set(range(1, 7))
    assert [row['finder_id'] for row in store.all(SCOPE, 'apply_card')] == [6]
    assert store.get(SCOPE, 'settings', 'finder_pool') is None
    assert store.episodes(SCOPE, 'submitted_voice') == voice
    for kind, records in protected.items():
        assert store.all(SCOPE, kind) == [r for r in records if r['id'] != 'finder_pool']

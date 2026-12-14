import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from career_agent.api import LOCAL_SCOPE, create_app
from career_agent.apply_deck import decide, deck
from career_agent.finder.backlog import Backlog
from career_agent.finder.criteria import Criteria
from career_agent.store import Store, now


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path)
    Backlog(store, LOCAL_SCOPE)
    return store


def add(store, n, title='Data Analyst', score=70, scope=LOCAL_SCOPE, **overrides):
    job = dict(company=f'Employer {n}', title=title, location='Toronto', ats='greenhouse',
               url=f'https://job-boards.greenhouse.io/orbit/jobs/{n}', overall=score)
    job.update(overrides)
    with store.db() as db:
        db.execute("""INSERT INTO finder_jobs(id,scope,run_id,canonical_url,company_key,route,posting,created_at,overall)
            VALUES (?,?,'fixture',?,?,'fixture',?,?,?)""",
                   (n, scope, job['url'], job['company'], json.dumps(job), now(), score))
    return job


def test_no_reorders_close_matches_only_and_fades_without_changing_model_grade(store, tmp_path):
    add(store, 1)
    add(store, 2, score=60)
    add(store, 3, 'Operations Analyst', 59)
    add(store, 4, scope='other')
    client = TestClient(create_app(tmp_path))
    for _ in range(2):
        client.post('/finder/jobs/1/feedback', json={'feedback': 'no'}).raise_for_status()
    unrelated, match = client.get('/finder/backlog').json()
    assert unrelated['id'] == 3 and unrelated['rank_score'] is None
    assert match['overall'] == 60 and match['rank_score'] == 58 and match['band'] == 'Good Fit'
    assert 'similar roles' in match['rank_reason']
    criteria = Criteria(enabled_routes=[])
    later = datetime.now(timezone.utc).date() + timedelta(days=60)
    ranked, _ = Backlog(store, LOCAL_SCOPE).rank(criteria, later)
    assert ranked[0]['rank_score'] == 59 and ranked[0]['overall'] == 60
    assert 'rank_score' not in Backlog(store, 'other').rank(criteria, later)[0][0]


@pytest.mark.parametrize('reason, original, similar, unrelated', [
    ('Location · commute', {}, {'title': 'Chef'}, {'location': 'Austin'}),
    ('Company', {}, {'company': 'Employer 1 Inc.', 'title': 'Chef'}, {}),
    ('Too senior', {'title': 'Senior Analyst'}, {'title': 'Sr. Designer'}, {'title': 'Analyst'}),
    ('Salary', {'salary': 'USD 90000 per year'}, {'salary': 'USD 80000 per year'}, {'salary': 'CAD 50000 per year'}),
])
def test_apply_rejection_targets_chosen_feature_in_both_queues(store, reason, original, similar, unrelated):
    for n, fields in enumerate([original, similar, unrelated], 1):
        job = add(store, n, **fields)
        store.put(LOCAL_SCOPE, 'apply_card', f'finder-{n}', dict(finder_id=n, status='ready', version=1, job=job))
    decide(store, LOCAL_SCOPE, 1, action='reject', note=reason, version=1)
    review = [c for c in deck(store, LOCAL_SCOPE)['cards'] if c['status'] == 'ready']
    assert [c['finder_id'] for c in review] == [3, 2]
    assert review[1]['job']['rank_score'] == 67
    rows, _ = Backlog(store, LOCAL_SCOPE).rank(Criteria(enabled_routes=[]), datetime.now(timezone.utc))
    assert [r['id'] for r in rows] == [3, 2]
    assert rows[1]['rank_score'] == 67 and 'rank_score' not in rows[0]


def test_repeat_feedback_is_capped_and_automatic_skips_are_neutral(store):
    backlog = Backlog(store, LOCAL_SCOPE)
    for n in range(12):
        add(store, n)
        if n < 10:
            backlog.mark(n, 'no', '', 'skipped')
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET status='skipped' WHERE id=10")
    rows, _ = backlog.rank(Criteria(enabled_routes=[]), datetime.now(timezone.utc))
    assert rows[0]['rank_score'] == 62


def test_decaying_preference_changes_order_without_archiving(store):
    backlog = Backlog(store, LOCAL_SCOPE)
    add(store, 1)
    add(store, 2)
    add(store, 3, 'Chef', 69)
    backlog.mark(1, 'no', '', 'skipped')
    backlog.mark(2, 'yes', '', 'saved')
    rows, archived = backlog.rank(Criteria(enabled_routes=[], backlog_cap=1), datetime.now(timezone.utc))
    assert archived == [] and [row['id'] for row in rows] == [3, 2]
    assert rows[1]['status'] == 'saved' and rows[1]['rank_score'] == 68


def test_expired_unread_jobs_do_not_start_preparation_or_displace_current_cards(store):
    from career_agent.apply_deck import saved_ids

    for n, published in enumerate(['2001-01-01', '2002-01-01', None], 1):
        job = add(store, n, posted_at=published)
        if n > 1:
            store.put(LOCAL_SCOPE, 'apply_card', f'finder-{n}', dict(finder_id=n, status='ready', version=1, job=job))
    assert saved_ids(store, LOCAL_SCOPE, include_new=True) == []
    result = deck(store, LOCAL_SCOPE)
    assert result['unprepared'] == 0
    assert [c['finder_id'] for c in result['cards']] == [3, 2]


@pytest.mark.parametrize('score', [70, None])
@pytest.mark.parametrize('reason, match', [
    ("I don't want manager roles", 'Manager, Customer Operations'),
    ('No software engineering roles', 'Senior Software Engineer'),
])
def test_role_preferences_reorder_only_and_rejections_stay_in_history(store, reason, match, score):
    from career_agent.apply_deck import saved_ids, week_start, chicago_today
    from career_agent.profile_facts import profile_facts

    for i, title in enumerate(['First vacancy', match, 'Researcher'], 1):
        job = add(store, i, title=title, company='One Company', score=score)
        store.put(LOCAL_SCOPE, 'apply_card', f'finder-{i}', dict(finder_id=i, status='ready', version=1, job=job))
    with store.db() as db:
        db.executemany('INSERT INTO weekly_picks VALUES (?,?,?)', [
            (LOCAL_SCOPE, week_start(chicago_today()), i) for i in range(1, 4)])
    assert deck(store, LOCAL_SCOPE)['weekly_review_ids'] == [1, 2, 3]
    decide(store, LOCAL_SCOPE, 1, action='reject', note=reason, version=1)
    fact, = profile_facts(store, LOCAL_SCOPE)
    assert fact['source_kind'] == 'card_rejection' and fact['source_ref'] == 'finder-1'
    assert fact['quote'] == reason and fact['value']['title'] == 'First vacancy'

    snapshot = deck(store, LOCAL_SCOPE)
    assert [c['finder_id'] for c in snapshot['cards']] == snapshot['weekly_review_ids'] == [3, 2]
    assert [p['finder_id'] for p in snapshot['pipeline'] if p['status'] == 'rejected_by_user'] == [1]
    assert snapshot['cards'][1]['job']['overall'] == score
    assert 'roles' in snapshot['cards'][1]['job']['rank_reason']

    add(store, 4, title=match, score=score)
    add(store, 5, title='Unrelated', score=score)
    assert saved_ids(store, LOCAL_SCOPE, include_new=True) == [5, 4]
    for i, title in enumerate([match, 'Other'], 6):
        add(store, i, title=title, score=score, scope='other')
    assert saved_ids(store, 'other', include_new=True) == [6, 7]
    assert not profile_facts(store, 'other')


def test_unexplained_skip_excludes_same_vacancy_under_alternate_listing(store):
    from career_agent.apply_deck import saved_ids
    from career_agent.job_identity import canonical_posting
    from career_agent.profile_facts import profile_facts

    original = add(store, 1)
    add(store, 2, company=original['company'])
    add(store, 3, company=original['company'])
    key = canonical_posting(original['url'])
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET employer_key=? WHERE id IN (1,2)", (key,))
    backlog = Backlog(store, LOCAL_SCOPE)
    for _ in range(2):
        backlog.mark(1, 'no', None, 'skipped', backlog_only=True)
    fact, = profile_facts(store, LOCAL_SCOPE)
    assert fact['value']['employer_key'] == key and fact['value']['deprioritize'] == []
    assert fact['source_kind'] == 'finder_skip'
    assert backlog.duplicate_reason(key, original['company']) == 'previously skipped this posting'
    with pytest.raises(ValueError):
        backlog.mark(1, 'yes', '', 'saved')
    assert saved_ids(store, LOCAL_SCOPE, include_new=True) == [3]
    rows, _ = backlog.rank(Criteria(enabled_routes=[]), datetime.now(timezone.utc).date())
    assert [row['id'] for row in rows] == [3]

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


def test_no_breaks_ties_only_for_related_jobs_without_changing_fit(store, tmp_path):
    add(store, 1)
    add(store, 2, score=60)
    add(store, 3, 'Operations Analyst', 59)
    add(store, 4, scope='other')
    client = TestClient(create_app(tmp_path))
    for _ in range(2):
        client.post('/finder/jobs/1/feedback', json={'feedback': 'no'}).raise_for_status()
    unrelated, match = client.get('/finder/backlog').json()
    assert [unrelated['id'], match['id']] == [3, 2]
    assert unrelated['overall'] == match['overall'] == match['rank_score']
    criteria = Criteria(enabled_routes=[])
    later = datetime.now(timezone.utc).date() + timedelta(days=60)
    ranked, _ = Backlog(store, LOCAL_SCOPE).rank(criteria, later)
    assert [r['id'] for r in ranked] == [3, 2]
    assert Backlog(store, 'other').rank(criteria, later)[0][0]['overall'] == match['overall']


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
    assert review[1]['job']['overall'] == review[0]['job']['overall'] == 70
    rows, _ = Backlog(store, LOCAL_SCOPE).rank(Criteria(enabled_routes=[]), datetime.now(timezone.utc))
    assert rows == []  # Already delivered to review.


def test_repeat_feedback_never_changes_fit_and_automatic_skips_are_neutral(store):
    backlog = Backlog(store, LOCAL_SCOPE)
    for n in range(12):
        add(store, n)
        if n < 10:
            backlog.mark(n, 'no', '', 'skipped')
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET status='skipped' WHERE id=10")
    rows, _ = backlog.rank(Criteria(enabled_routes=[]), datetime.now(timezone.utc))
    assert [row['id'] for row in rows] == [11]
    assert rows[0]['rank_score'] == rows[0]['overall']


def test_too_senior_uses_posting_text_and_only_changes_this_users_search_and_order(store, tmp_path):
    from career_agent.finder.ranking import prioritize_titles, signals
    from career_agent.profile_facts import profile_facts

    client = TestClient(create_app(tmp_path))
    add(store, 1, 'Project Manager', description='Requires 5-7 years of experience.')
    add(store, 2, 'Data Analyst', description='Manage a team of five analysts.')
    add(store, 3, 'Director of Operations')
    add(store, 4, 'Project Manager', description='Document project plans.')
    add(store, 5, 'Data Analyst', description='1 year of experience required.')
    titles = ['Senior Analyst', 'Analyst']

    def search(scope):
        with store.db() as db:
            return prioritize_titles(titles, signals(db, scope, datetime.now(timezone.utc)))

    reason = 'Too senior · I need a smaller project.'
    client.post('/finder/jobs/1/feedback', json={'feedback': 'no', 'note': reason}).raise_for_status()
    fact, = profile_facts(store, LOCAL_SCOPE)
    assert fact['source_kind'] == 'finder_skip' and fact['source_ref'] == 'finder-1' and fact['quote'] == reason
    assert fact['value']['deprioritize_from_level'] == 'Mid-Senior'
    assert '5' in fact['value']['level_evidence']
    assert search(LOCAL_SCOPE) == titles[::-1] and search('other') == titles
    rows = client.get('/finder/backlog').json()
    assert [r['id'] for r in rows] == [2, 4, 5, 3]
    assert all(r['overall'] == r['rank_score'] for r in rows)
    assert rows[0]['posting_level']['level'] == 'Unknown'
    client.put('/finder/preferences/signals/1', json={'enabled': False}).raise_for_status()
    assert search(LOCAL_SCOPE) == titles
    assert [r['id'] for r in client.get('/finder/backlog').json()] == [2, 3, 4, 5]


def test_too_senior_on_unknown_level_does_not_downgrade_all_unknowns(store, tmp_path):
    client = TestClient(create_app(tmp_path))
    add(store, 1, 'Program Manager')
    add(store, 2, 'Program Manager')
    add(store, 3, 'Program Manager', description='1 year of experience required.')
    add(store, 4, 'Account Manager')
    client.post('/finder/jobs/1/feedback', json={'feedback': 'no', 'note': 'too senior'}).raise_for_status()
    rows = client.get('/finder/backlog').json()
    assert [r['id'] for r in rows] == [3, 4, 2]
    assert len({r['rank_score'] for r in rows}) == 1


def test_saved_job_is_not_redelivered_or_archived(store):
    backlog = Backlog(store, LOCAL_SCOPE)
    add(store, 1)
    add(store, 2)
    add(store, 3, 'Chef', 69)
    backlog.mark(1, 'no', '', 'skipped')
    backlog.mark(2, 'yes', '', 'saved')
    rows, archived = backlog.rank(Criteria(enabled_routes=[], backlog_cap=1), datetime.now(timezone.utc))
    assert archived == [] and [row['id'] for row in rows] == [3]
    with store.db() as db:
        assert db.execute('SELECT status FROM finder_jobs WHERE id=2').fetchone()[0] == 'saved'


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
    assert snapshot['cards'][1]['job'].get('rank_score') is None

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
    add(store, 4, company=original['company'], location='Vancouver')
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
    assert saved_ids(store, LOCAL_SCOPE, include_new=True) == [4]
    rows, _ = backlog.rank(Criteria(enabled_routes=[]), datetime.now(timezone.utc).date())
    assert [row['id'] for row in rows] == [4]


def test_different_manager_jobs_never_create_a_blanket_manager_penalty(store, tmp_path):
    from career_agent.finder.ranking import preferences_view
    from career_agent.profile_facts import profile_facts

    for i, title in enumerate(['Partnerships Manager', 'Regional Manager', 'Manager, Retention'], 1):
        add(store, i, title)
    add(store, 4, 'Customer Success Manager', 75)
    add(store, 5, 'Analyst', 72)
    add(store, 6, 'Sales Manager', scope='other')
    add(store, 7, 'Customer Success Manager')
    client = TestClient(create_app(tmp_path))

    def order():
        return [(r['id'], r['rank_score'] or r['overall']) for r in client.get('/finder/backlog').json()
                if r['id'] in (4, 5)]

    initial = order()
    assert [i for i, _ in initial] == [4, 5]
    for i, reason in enumerate([None, 'Other · Team size', 'Too many meetings'], 1):
        client.post(f'/finder/jobs/{i}/feedback', json={'feedback': 'no', 'note': reason}).raise_for_status()
    assert order() == initial
    Backlog(store, LOCAL_SCOPE).mark(7, 'yes', '', 'saved')
    assert order() == initial
    assert any(f['key'] == 'preferences.approval.7' and f['source_kind'] == 'finder_save'
               for f in profile_facts(store, LOCAL_SCOPE))
    signals = client.get('/finder/preferences').json()['signals']
    assert {s['id'] for s in signals} == {1, 2, 3, 7}
    assert all(s['enabled'] and s['features'] == ['similar roles'] for s in signals)
    assert any(s['note'] == 'Too many meetings' and s['feedback'] == 'no' for s in signals)
    for i in (1, 2, 3, 7):
        client.put(f'/finder/preferences/signals/{i}', json={'enabled': False}).raise_for_status()
    assert order() == initial
    assert not any(s['enabled'] for s in client.get('/finder/preferences').json()['signals'])
    client.put('/finder/preferences/signals/7', json={'enabled': True}).raise_for_status()
    assert order() == initial
    assert all(r['id'] not in (1, 2, 3) for r in client.get('/finder/backlog').json())
    assert not preferences_view(store, 'other')['signals']
    Backlog(store, 'other').mark(6, 'yes', '')
    assert client.put('/finder/preferences/signals/6', json={'enabled': False}).status_code == 404
    assert preferences_view(store, 'other')['signals'][0]['enabled']


@pytest.mark.parametrize('phrase', ['print technician', 'manager', 'software engineer'])
def test_reason_is_a_personal_reversible_fact(store, tmp_path, phrase):
    from career_agent.profile_facts import profile_facts

    client = TestClient(create_app(tmp_path))
    for n, scope in enumerate([LOCAL_SCOPE, 'other']):
        for i, (title, score) in enumerate([(phrase, 77), (f'Senior {phrase}', 75), ('Analyst', 72)], 1):
            add(store, 10 * n + i, title, score, scope)

    def ranked(scope):
        jobs, _ = Backlog(store, scope).rank(Criteria(enabled_routes=[]), datetime.now(timezone.utc))
        return [(j['title'], j.get('rank_score', j['overall'])) for j in jobs if j['title'] != phrase]

    from career_agent.finder.ranking import prioritize_titles, signals

    def search(scope):
        with store.db() as db:
            return prioritize_titles([phrase, "Analyst"], signals(db, scope, datetime.now(timezone.utc)))

    assert search(LOCAL_SCOPE) == search("other") == [phrase, "Analyst"]
    original = ranked('other')
    assert ranked(LOCAL_SCOPE) == original
    reason = "I'm not a " + phrase
    client.post('/finder/jobs/1/feedback', json={'feedback': 'no', 'note': reason}).raise_for_status()
    fact, = profile_facts(store, LOCAL_SCOPE)
    assert fact['value']['deprioritize'] == [phrase + ' roles']
    assert fact['quote'] == reason and fact['source_ref'] == 'finder-1'
    assert ranked(LOCAL_SCOPE) == original[::-1]
    assert search(LOCAL_SCOPE) == ["Analyst", phrase] and search("other") == [phrase, "Analyst"]
    assert ranked('other') == original and not profile_facts(store, 'other')
    client.put('/finder/preferences/signals/1', json={'enabled': False}).raise_for_status()
    assert ranked(LOCAL_SCOPE) == ranked('other') == original
    assert search(LOCAL_SCOPE) == search("other") == [phrase, "Analyst"]

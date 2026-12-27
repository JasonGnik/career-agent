import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from career_agent.api import LOCAL_SCOPE, create_app
from career_agent.apply_deck import decide, deck, saved_ids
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


def test_weekly_picks_and_backlog_use_selected_resume_without_changing_answers(store, tmp_path):
    client = TestClient(create_app(tmp_path))
    add(store, 1, description='Experience with Python required.')
    add(store, 2, description='Experience with SQL required.')
    assert saved_ids(store, LOCAL_SCOPE, include_new=True) == [1, 2]
    for skill, expected in [('SQL', [2, 1]), ('Python', [1, 2])]:
        resume = f'Example Candidate\nSkills\n{skill}\n'.encode()
        client.post('/profile/import/resume', files={'file': ('resume.txt', resume, 'text/plain')}).raise_for_status()
        assert saved_ids(store, LOCAL_SCOPE, include_new=True) == expected
        assert [row['id'] for row in client.get('/finder/backlog').json()] == expected
        assert 'skills' not in client.get('/profile/intake').json()['values']


def test_recent_postings_lead_finder_preparation_and_application_review(store):
    today = datetime.now(timezone.utc).date()
    for job_id, (age, fit) in enumerate(((17, 95), (7, 70), (None, 69), (1, 65), (-1, 69), (8, 80)), 1):
        posted_at = (today - timedelta(days=age)).isoformat() if age is not None else None
        add(store, job_id, posted_at=posted_at, score=fit)

    rows, _ = Backlog(store, LOCAL_SCOPE).rank(Criteria(enabled_routes=[]), today)
    order = [row['id'] for row in rows]
    assert order[:4] == [1, 2, 4, 6] and set(order[4:]) == {3, 5}
    assert rows[1]['rank_score'] == 90 and rows[1]['overall'] == 70
    assert '+20 points' in rows[1]['rank_reason']
    assert saved_ids(store, LOCAL_SCOPE, include_new=True, as_of=today) == [1, 2, 4, 6, 3]

    for row in rows:
        job_id = row['id']
        store.put(LOCAL_SCOPE, 'apply_card', f'finder-{job_id}',
                  dict(finder_id=job_id, status='ready', version=1, job=row))
    review = [card['finder_id'] for card in deck(store, LOCAL_SCOPE)['cards']]
    assert review[:4] == order[:4] and set(review[4:]) == {3, 5}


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
    assert ranked[1]['rank_score'] == 59 and ranked[1]['overall'] == 60
    assert 'rank_score' not in Backlog(store, 'other').rank(criteria, later)[0][0]


@pytest.mark.parametrize('reason, original, similar, unrelated', [
    ('Location · commute', {}, {'title': 'Chef'}, {'location': 'Austin'}),
    ('Company', {}, {'company': 'Employer 1 Inc.', 'title': 'Chef'}, {}),
    ('Too senior', {'site_seniority': 'Senior'}, {'site_seniority': 'Mid-Senior level'}, {'title': 'Analyst'}),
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


def test_too_senior_uses_posting_text_and_only_changes_this_users_search_and_order(store, tmp_path):
    from career_agent.finder.ranking import prioritize_titles, signals
    from career_agent.profile_facts import profile_facts

    client = TestClient(create_app(tmp_path))
    add(store, 1, 'Project Manager', site_seniority='Senior', description='Requires 5-7 years of experience.')
    add(store, 2, 'Data Analyst', site_seniority='Senior', description='Manage a team of five analysts.')
    add(store, 3, 'Director of Operations', site_seniority='Director')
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
    assert '7' in fact['value']['level_evidence']
    assert search(LOCAL_SCOPE) == titles and search('other') == titles
    rows = client.get('/finder/backlog').json()
    assert [r['id'] for r in rows] == [4, 5, 2, 3]
    assert all(r['overall'] == 70 for r in rows)
    assert all('seniority' in r['rank_reason'] for r in rows[2:])
    client.put('/finder/preferences/signals/1', json={'enabled': False}).raise_for_status()
    assert search(LOCAL_SCOPE) == titles
    assert [r['id'] for r in client.get('/finder/backlog').json()] == [2, 3, 4, 5]


def test_too_senior_on_unknown_level_does_not_downgrade_all_unknowns(store, tmp_path):
    client = TestClient(create_app(tmp_path))
    add(store, 1, 'Program Manager')
    add(store, 2, 'Program Manager')
    add(store, 3, 'Program Manager', site_seniority='Entry', description='1 year of experience required.')
    add(store, 4, 'Account Manager')
    client.post('/finder/jobs/1/feedback', json={'feedback': 'no', 'note': 'too senior'}).raise_for_status()
    rows = client.get('/finder/backlog').json()
    assert [r['id'] for r in rows] == [3, 4, 2]
    assert [r['rank_score'] for r in rows] == [None, None, 67]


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


def test_expired_jobs_do_not_start_preparation_but_dated_cards_precede_undated(store):
    from career_agent.apply_deck import saved_ids

    for n, published in enumerate(['2001-01-01', '2002-01-01', None], 1):
        job = add(store, n, posted_at=published)
        if n > 1:
            store.put(LOCAL_SCOPE, 'apply_card', f'finder-{n}', dict(finder_id=n, status='ready', version=1, job=job))
    assert saved_ids(store, LOCAL_SCOPE, include_new=True) == []
    result = deck(store, LOCAL_SCOPE)
    assert result['unprepared'] == 0
    assert [c['finder_id'] for c in result['cards']] == [2, 3]


@pytest.mark.parametrize('score', [70, None])
@pytest.mark.parametrize('reason, match', [
    ("I don't want manager roles", 'Manager, Customer Operations'),
    ('No software engineering roles', 'Senior Software Engineer'),
])
def test_role_preferences_reorder_only_and_rejections_stay_in_history(store, reason, match, score):
    from career_agent.apply_deck import saved_ids
    from career_agent.review_capacity import week_start, chicago_today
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
    assert snapshot['cards'][1]['job']['overall'] == (score if score is not None else 25)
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


def test_different_manager_jobs_teach_one_reversible_pattern_without_cutting(store, tmp_path):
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

    assert order() == [(4, 75), (5, 72)]
    for i, reason in enumerate([None, 'Other · Team size', 'Too many meetings'], 1):
        client.post(f'/finder/jobs/{i}/feedback', json={'feedback': 'no', 'note': reason}).raise_for_status()
    assert order() == [(5, 72), (4, 69)]
    client.post('/finder/jobs/7/feedback', json={'feedback': 'yes'}).raise_for_status()
    assert order() == [(5, 72), (4, 71)]
    assert any(f['key'] == 'preferences.approval.7' and f['source_kind'] == 'finder_save'
               for f in profile_facts(store, LOCAL_SCOPE))
    signals = client.get('/finder/preferences').json()['signals']
    assert {s['id'] for s in signals} == {1, 2, 3, 7}
    assert all(s['enabled'] and s['features'] == ['similar roles'] for s in signals)
    assert any(s['note'] == 'Too many meetings' and s['feedback'] == 'no' for s in signals)
    for i in (1, 2, 3, 7):
        client.put(f'/finder/preferences/signals/{i}', json={'enabled': False}).raise_for_status()
    assert order() == [(4, 75), (5, 72)]
    assert not any(s['enabled'] for s in client.get('/finder/preferences').json()['signals'])
    client.put('/finder/preferences/signals/7', json={'enabled': True}).raise_for_status()
    assert order() == [(4, 77), (5, 72)]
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
    assert ranked(LOCAL_SCOPE) == [('Analyst', 72), (f'Senior {phrase}', 67)]
    assert search(LOCAL_SCOPE) == ["Analyst", phrase] and search("other") == [phrase, "Analyst"]
    assert ranked('other') == original and not profile_facts(store, 'other')
    client.put('/finder/preferences/signals/1', json={'enabled': False}).raise_for_status()
    assert ranked(LOCAL_SCOPE) == ranked('other') == original
    assert search(LOCAL_SCOPE) == search("other") == [phrase, "Analyst"]


@pytest.mark.parametrize('prior_score', [None, 99])
def test_local_fit_backfills_once_and_tracks_selected_resume(store, tmp_path, prior_score):
    client = TestClient(create_app(tmp_path))
    description = """We are a world leader in payments.
What you'll do
Build dashboards to track invoice disputes.
Investigate billing errors with finance.
Required: SQL and Python
Preferred: AWS
We are an equal opportunity employer."""
    add(store, 1, score=prior_score, description=description)
    add(store, 2, score=None, description=description, scope='other')
    for skill in ('SQL', 'Python'):
        resume = f'Example Candidate\nSkills\n{skill}\n'.encode()
        client.post('/profile/import/resume', files={'file': ('resume.txt', resume, 'text/plain')}).raise_for_status()
        row, = client.get('/finder/backlog').json()
        assert row['brief'] == 'Build dashboards to track invoice disputes. Investigate billing errors with finance.'
        assert row['score'] == row['overall'] and row['band']
        assert {c['label']: c['status'] for c in row['required_skills']} == {
            label: 'matched' if label == skill else 'gap' for label in ('SQL', 'Python')}
        preferred, = row['preferred_skills']
        assert preferred['label'] == 'AWS' and preferred['status'] == 'gap'
        assert all(c['evidence'] in description for c in row['required_skills'] + [preferred])
        with store.db() as db:
            assert db.execute('SELECT score FROM finder_jobs WHERE id=2').fetchone()[0] is None
            revision = db.execute('SELECT revision FROM deck_versions WHERE scope=?', (LOCAL_SCOPE,)).fetchone()[0]
        assert client.get('/finder/backlog').json() == [row]
        with store.db() as db:
            assert db.execute('SELECT revision FROM deck_versions WHERE scope=?', (LOCAL_SCOPE,)).fetchone()[0] == revision


def test_poor_fits_follow_stronger_matches_even_when_fresh(store):
    today = datetime.now(timezone.utc).date()
    for job_id, (age, fit) in enumerate(((0, 29), (8, 40), (7, 30)), 1):
        job = add(store, job_id, score=fit, posted_at=(today - timedelta(days=age)).isoformat())
        store.put(LOCAL_SCOPE, 'apply_card', f'finder-{job_id}',
                  dict(finder_id=job_id, status='ready', version=1, job=job))
    rows, _ = Backlog(store, LOCAL_SCOPE).rank(Criteria(enabled_routes=[]), today)
    assert [r['id'] for r in rows] == [3, 2, 1]
    assert [c['finder_id'] for c in deck(store, LOCAL_SCOPE)['cards']] == [3, 2, 1]


def test_positive_ranking_reason_names_the_liked_job(store):
    from career_agent.finder.ranking import toggle_signal

    add(store, 1)
    add(store, 2)
    backlog = Backlog(store, LOCAL_SCOPE)
    backlog.mark(1, 'yes', None)
    rows, _ = backlog.rank(Criteria(enabled_routes=[]), datetime.now(timezone.utc).date())
    match = next(r for r in rows if r['id'] == 2)
    assert 'Data Analyst at Employer 1' in match['rank_reason']
    store.put(LOCAL_SCOPE, 'apply_card', 'finder-2', dict(finder_id=2, status='ready', version=1, job=match))
    toggle_signal(store, LOCAL_SCOPE, 1, False)
    job = deck(store, LOCAL_SCOPE)['cards'][0]['job']
    assert not job.get('rank_reason') and job.get('rank_score') is None


def test_only_top_five_current_reviewable_nonpoor_picks_are_highlighted(store):
    from career_agent.review_capacity import chicago_today, week_start
    for n in range(1, 9):
        job = add(store, n, score=90 - n if n != 8 else 29)
        form = dict(ats='workday' if n == 4 else 'greenhouse', board='orbit', job_id=str(n), title=job['title'],
                    apply_url=job['url'], source_url=job['url'], fields=[
                        dict(id='city', name='city', label='City', type='text', raw_type='text', required=False)])
        store.put(LOCAL_SCOPE, 'apply_card', f'finder-{n}',
                  dict(finder_id=n, status='awaiting_answer' if n == 4 else 'ready', version=1, job=job, form=form,
                       answers={'city': dict(value=None, source='', reason='', needs_review=False)}))
        if n != 1:
            with store.db() as db:
                db.execute('INSERT INTO weekly_picks VALUES (?,?,?)', (LOCAL_SCOPE, week_start(chicago_today()), n))

    def focus():
        return [c['finder_id'] for c in deck(store, LOCAL_SCOPE)['cards'] if c['job'].get('weekly_focus')]

    assert focus() == [2, 3, 4, 5, 6]
    for n in (2, 3):
        Backlog(store, LOCAL_SCOPE).mark(n, 'no', None)
    assert focus() == [4, 5, 6, 7]


def test_pay_context_uses_independent_recent_local_employers_and_reports_prior_listing(store):
    today = datetime.now(timezone.utc).date()

    def add_recent(n, age=5, **kwargs):
        return add(store, n, posted_at=(today - timedelta(days=age)).isoformat(), **kwargs)

    job = add_recent(1, company='Studio', location='Chicago, IL')
    store.put(LOCAL_SCOPE, 'apply_card', 'finder-1', dict(finder_id=1, status='ready', version=1, job=job))
    add_recent(2, company='Studio', location='Chicago, IL', age=40)
    pay = 'USD 80000–110000 year'
    for n, overrides in enumerate([dict(company='First'), dict(company='First Inc.'),
                                  dict(salary='CAD 80000–110000 year'), dict(title='Analyst II'),
                                  dict(scope='other'), dict(location='Boston, MA'), dict(age=100),
                                  dict(salary='USD 80000–110000'), dict(salary='USD 80–110 hour'),
                                  dict(salary='80000–110000 year'), dict(salary='USD 90000–120000 year')], 3):
        add_recent(n, **({'location': 'Chicago, IL', 'salary': pay} | overrides))
    result = deck(store, LOCAL_SCOPE)['cards'][0]['job']
    assert not result.get('pay_estimate')
    assert result['previous_listing'] == (today - timedelta(days=40)).isoformat()
    add_recent(14, location='Chicago, IL', salary='USD 100000–130000 year')
    result = deck(store, LOCAL_SCOPE)['cards'][0]['job']
    assert result['pay_estimate']['range'] == '$90,000–$120,000'
    assert len(result['pay_estimate']['employers']) == 3
    store.put(LOCAL_SCOPE, 'apply_card', 'finder-1',
              dict(finder_id=1, status='ready', version=2, job=dict(job, salary=pay)))
    assert not deck(store, LOCAL_SCOPE)['cards'][0]['job'].get('pay_estimate')


def test_weekly_selection_preserves_unscored_assessment(store, tmp_path):
    client = TestClient(create_app(tmp_path))
    resume = b'Example Candidate\nSkills\nSQL'
    client.post('/profile/import/resume', files={'file': ('resume.txt', resume)}).raise_for_status()
    add(store, 1, score=None, description='Required: SQL')
    supplied = json.dumps({'brief': 'Supplied'})
    with store.db() as db:
        db.execute('UPDATE finder_jobs SET assessment=? WHERE id=1', (supplied,))
    saved_ids(store, LOCAL_SCOPE, include_new=True)
    with store.db() as db:
        assert db.execute('SELECT assessment FROM finder_jobs WHERE id=1').fetchone()[0] == supplied

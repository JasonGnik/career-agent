"""Offline admission and repeat-search behavior for real Finder branches."""
from dataclasses import replace

import pytest

from career_agent.finder.criteria import Criteria, JobRecord
from career_agent.finder.graph import Finder
from career_agent.store import Store, ident


def opening(n, **changes):
    return replace(JobRecord('Orbit', 'Data Analyst', 'Chicago', f'https://job-boards.greenhouse.io/orbit/jobs/{n}',
                             None, 'Analyze reporting data.', 'fixture', 'orbit'), **changes)


def search(tmp_path, *rows, **options):
    class Feed:
        route = 'fixture'
        batch_size = 10

        def search(self, query, criteria, budget):
            return rows

    criteria = Criteria(target_roles=['Data Analyst'], locations=['Chicago'], enabled_routes=['fixture'], **options)
    return Finder(Store(tmp_path), 'candidate', ident(), criteria, None, {'fixture': Feed()})


@pytest.mark.parametrize('other_title', ['Data Analyst II', 'Data Analyst - Remote Systems'])
def test_skipped_repost_stays_hidden_and_other_roles_can_return(tmp_path, other_title):
    initial = search(tmp_path, opening(1, location="Chicago, IL"))
    (first,), _ = initial.run()
    initial.backlog.mark(first['id'], 'no', '', 'skipped')
    rows, summary = search(
        tmp_path,
        opening(2, title='Data Analyst (Reposted)', company='ORBIT, Inc.', location='Chicago, IL'),
        opening(3, title='Data Analyst - Repost', location='Chicago, IL, United States', url='https://jobs.lever.co/orbit/other'),
        opening(4, title='Data Analyst (Remote)', location='Remote, US'),
        opening(5, title=other_title),
    ).run()
    # A remote listing at a distinct URL is a new location, not the rejected local job.
    assert {r['title'] for r in rows} == {other_title, 'Data Analyst (Remote)'}
    assert summary['overall']['judged'] == 2


def test_closure_and_talent_pool_are_rejected_before_scoring(tmp_path):
    rows, summary = search(
        tmp_path,
        opening(1, description='This job has expired. Visit our careers page.'),
        opening(2, description='No longer accepting applications'),
        opening(3, description='Thank you! This position has been filled.'),
        opening(4, title='Data Analyst - Talent Pool'),
        opening(5, description='Build reports. We remove postings once the position has been filled.'),
    ).run()
    assert [r['url'] for r in rows] == [opening(5).url]
    assert summary['overall']['judged'] == 1


def test_changed_location_and_age_filter_unread_rows_and_preserve_saved_decisions(tmp_path):
    from datetime import date, timedelta
    from career_agent.apply_deck import saved_ids
    today = date(2026, 12, 12)
    runner = search(tmp_path, opening(1, posted_at=today.isoformat()),
                    opening(2, company='Orbit Two', posted_at=today.isoformat()))
    runner.today = today
    (saved, unread), _ = runner.run()
    runner.backlog.mark(saved['id'], 'yes', '', 'saved')
    for changes in [dict(locations=['Toronto']), dict(posted_within_days=7)]:
        criteria = runner.criteria.model_copy(update=changes)
        rows, _ = runner.backlog.rank(criteria, today + timedelta(days=8))
        assert rows == []
        assert saved_ids(runner.store, runner.scope, as_of=today) == [saved['id']]
    rows, _ = runner.backlog.rank(runner.criteria, today)
    assert [r['id'] for r in rows] == [unread['id']]


def test_unprepared_expired_role_releases_company_for_fresh_opening(tmp_path):
    from datetime import date

    initial = search(tmp_path, opening(1, posted_at='2025-01-01'))
    initial.run()
    later = search(tmp_path, opening(2, title='Data Analyst II', posted_at='2026-05-31'))
    later.today = date(2026, 6, 1)
    later.criteria.posted_within_days = 30
    (row,), _ = later.run()
    assert row['title'] == 'Data Analyst II' and row['rank_score'] == row['overall'] > 0
    assert later.backlog.agreement()['labels'] == 0


def test_expired_senior_and_wrong_city_are_rejected_before_scoring(tmp_path):
    from datetime import date
    runner = search(tmp_path, opening(1, posted_at='2026-11-01'),
                    opening(2, location='Boston'), opening(3, title='Senior Data Analyst'),
                    opening(4, description='Requires 6 years of experience in SQL.'),
                    opening(5, posted_at='2026-12-10'))
    runner.today = date(2026, 12, 12)
    runner.criteria.posted_within_days = 7
    runner.criteria.excluded_title_terms = ['senior']
    runner.criteria.max_years_required = 3
    rows, summary = runner.run()
    assert [r['url'] for r in rows] == [opening(5).url]
    assert summary['overall']['judged'] == 1


def test_employer_anniversary_is_not_a_candidate_requirement(tmp_path):
    text = 'Celebrating over 30 years of experience as design-build experts.'
    runner = search(tmp_path, opening(1, description=text + ' Requires 6 years of experience.'),
                    opening(2, description=text + ' Requires 2 years of experience.'))
    runner.criteria.max_years_required = 3
    rows, summary = runner.run()
    assert [r['url'] for r in rows] == [opening(2).url]
    assert summary['overall']['judged'] == 1


def test_identical_cross_board_mirror_scored_once_but_another_site_survives(tmp_path):
    text = 'Develop enterprise data products and train customer teams. ' * 30
    runner = search(tmp_path, opening(1, description=text),
                    opening(2, company='Alternate employer', description=text.upper()),
                    opening(3, company='Second site', location='Chicago, IL', description=text))
    rows, summary = runner.run()
    assert len(rows) == summary['overall']['judged'] == 2


def test_mirror_is_not_scored_again_after_interrupted_search(tmp_path):
    text = 'Analyze SQL data and support enterprise technical projects. ' * 30
    jobs = [opening(1, description=text), opening(2, company='Second'),
            opening(3, company='Alternate label', description=text)]

    def interrupted():
        yield from jobs[:2]
        raise OSError('Feed interrupted')

    runner = search(tmp_path, *jobs)
    feed = runner.sources['fixture']
    original = feed.search
    feed.search = lambda *args: interrupted()
    rows, summary = runner.run()
    assert summary['stop_reason'] == 'failed'
    assert {row['url'] for row in rows} == {job.url for job in jobs[:2]}
    feed.search = original
    retry = Finder(runner.store, runner.scope, runner.run_id, runner.criteria, None, runner.sources)
    repeated, summary = retry.run()
    assert [(r['id'], r['overall']) for r in repeated] == [(r['id'], r['overall']) for r in rows]
    assert summary['overall']['judged'] == summary['overall']['good_saved'] == 0


@pytest.mark.parametrize('target', [0, 1])
def test_every_distinct_role_is_scored_locally_without_a_target_cap(tmp_path, target):
    jobs = [opening(n, title=f'Data Analyst Team {n}') for n in range(125)]
    runner = search(tmp_path, *jobs, jobs[0], target_count=target, apply_threshold=100)
    rows, summary = runner.run()
    assert len(rows) == summary['outcome']['saved'] == summary['overall']['passed_filter'] == len(jobs)
    assert summary['outcome']['judged'] == len(jobs)
    assert {row['url'] for row in rows} == {job.url for job in jobs}
    assert all(row['overall'] == row['rank_score'] > 0 and row['scores'] is None
               and row['criteria_checks'] and row['rank_reason'] for row in rows)
    assert runner.store.run_cost(runner.scope, runner.run_id)['charges'] == []


def test_exact_role_outranks_partial_title_in_either_feed_order(tmp_path):
    exact = opening(1, company='Orbit')
    partial = opening(2, company='Lunar', title='Data Analyst, Operations')
    rankings = []
    for name, jobs in [('forward', (exact, partial)), ('reverse', (partial, exact))]:
        rows, _ = search(tmp_path / name, *jobs).run()
        assert [row['url'] for row in rows] == [exact.url, partial.url]
        assert rows[0]['rank_score'] > rows[1]['rank_score']
        rankings.append([(row['overall'], row['rank_reason']) for row in rows])
    assert rankings[0] == rankings[1]


def test_management_duties_and_uncertain_years_survive_but_high_minimum_does_not(tmp_path):
    runner = search(tmp_path,
                    opening(1, company='Pilot', description='Manage a team. Requires 3-6 years of experience.'),
                    opening(2, company='Beacon', description='Requires 4-6 years of experience.'),
                    opening(3, company='Anchor', description=''), max_years_required=3)
    rows, summary = runner.run()
    assert {row['company'] for row in rows} == {'Pilot', 'Anchor'}
    assert next(row for row in rows if row['company'] == 'Anchor')['decision'] == 'maybe'
    assert summary['overall']['filter_rejects'] == 1


def test_restore_only_documented_recent_trims_preserving_user_decisions_and_rechecks(tmp_path):
    from datetime import datetime, timedelta, timezone
    from career_agent.finder.backlog import Backlog
    from career_agent.finder.queue import stored_settings

    today = datetime.now(timezone.utc)
    runner = search(tmp_path, *(opening(n, company=f'Orbit {n}', posted_at=today.date().isoformat())
                                for n in range(1, 9)))
    runner.run()
    store, scope = runner.store, runner.scope
    store.put(scope, 'settings', 'finder_criteria', stored_settings(runner.criteria))
    store.put(scope, 'eval_label', '5', dict(job_id=5, label='no'))
    store.event(scope, runner.run_id, 'finder_rank', {'trimmed': [1, 2, 3, 4, 5, 6]})
    store.event('other', runner.run_id, 'finder_rank', {'trimmed': [7]})
    with store.db() as db:
        db.execute("""CREATE UNIQUE INDEX finder_active_company ON finder_jobs(scope,company_key)
                      WHERE status IN ('new','saved','applied')""")
        db.execute("UPDATE finder_jobs SET status='skipped',overall=25")
        db.execute("UPDATE finder_jobs SET feedback='no' WHERE id=2")
        db.execute("UPDATE finder_jobs SET note='recheck: expired posting window' WHERE id=3")
        db.execute("UPDATE finder_jobs SET posting=json_set(posting,'$.posted_at',?) WHERE id=4",
                   ((today - timedelta(days=31)).isoformat(),))
        db.execute("UPDATE finder_jobs SET posting=json_set(posting,'$.location','Toronto') WHERE id=6")
    for _ in range(2):
        Backlog(store, scope)
        with store.db() as db:
            assert [tuple(row) for row in db.execute("SELECT id,overall FROM finder_jobs WHERE status='new'")] == [(1, 25)]
            assert db.execute("SELECT count(*) FROM finder_jobs WHERE status='skipped'").fetchone()[0] == 7

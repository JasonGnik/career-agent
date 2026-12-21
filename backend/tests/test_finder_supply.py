"""Offline admission and repeat-search behavior for real Finder branches."""
from dataclasses import replace

import pytest

from career_agent.finder.criteria import Criteria, JobRecord
from career_agent.finder.demo import Demo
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
    return Finder(Store(tmp_path), 'candidate', ident(), criteria, {'fixture': Feed()})


@pytest.mark.parametrize('other_title', ['Data Analyst II', 'Data Analyst - Remote Systems'])
def test_skipped_repost_costs_no_judgment_and_other_roles_can_return(tmp_path, other_title):
    initial = search(tmp_path, opening(1))
    (first,), _ = initial.run()
    initial.backlog.mark(first['id'], 'no', '', 'skipped')
    rows, summary = search(
        tmp_path,
        opening(2, title='Data Analyst (Reposted)', company='ORBIT, Inc.', location='Chicago, IL'),
        opening(3, title='Data Analyst - Repost', url='https://jobs.lever.co/orbit/other'),
        opening(4, title='Data Analyst (Remote)', location='Remote, US'),
        opening(5, title=other_title),
    ).run()
    assert [r['title'] for r in rows] == [other_title]
    assert summary['overall']['good_saved'] == 1


def test_closure_and_talent_pool_do_not_consume_judgments(tmp_path):
    rows, summary = search(
        tmp_path,
        opening(1, description='This job has expired. Visit our careers page.'),
        opening(2, description='No longer accepting applications'),
        opening(3, description='Thank you! This position has been filled.'),
        opening(4, title='Data Analyst - Talent Pool'),
        opening(5, description='Build reports. We remove postings once the position has been filled.'),
    ).run()
    assert [r['url'] for r in rows] == [opening(5).url]
    assert summary['overall']['good_saved'] == 1


def test_changed_location_and_age_hide_only_unread_rows(tmp_path):
    from datetime import date, timedelta
    today = date(2026, 12, 12)
    runner = search(tmp_path, opening(1, posted_at=today.isoformat()),
                    opening(2, company='Orbit Two', posted_at=today.isoformat()))
    runner.today = today
    (saved, unread), _ = runner.run()
    runner.backlog.mark(saved['id'], 'yes', '', 'saved')
    for changes in [dict(locations=['Toronto']), dict(posted_within_days=7)]:
        criteria = runner.criteria.model_copy(update=changes)
        rows, _ = runner.backlog.rank(criteria, today + timedelta(days=8))
        assert [r['id'] for r in rows] == [saved['id']]
    rows, _ = runner.backlog.rank(runner.criteria, today)
    assert {r['id'] for r in rows} == {saved['id'], unread['id']}


def test_unprepared_expired_role_releases_company_for_fresh_opening(tmp_path):
    from datetime import date

    initial = search(tmp_path, opening(1, posted_at='2025-01-01'))
    initial.run()
    later = search(tmp_path, opening(2, title='Data Analyst II', posted_at='2026-05-31'))
    later.today = date(2026, 6, 1)
    later.criteria.posted_within_days = 30
    (row,), _ = later.run()
    assert row['title'] == 'Data Analyst II' and row['rank_score'] == row['overall'] + 20
    assert later.backlog.agreement()['labels'] == 0


def test_senior_title_passes_but_expired_wrong_city_or_too_many_years_do_not(tmp_path):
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
    assert [r['url'] for r in rows] == [opening(5).url, opening(3).url]
    assert summary['overall']['good_saved'] == 2


def test_employer_anniversary_is_not_a_candidate_requirement(tmp_path):
    text = 'Celebrating over 30 years of experience as design-build experts.'
    runner = search(tmp_path, opening(1, description=text + ' Requires 6 years of experience.'),
                    opening(2, description=text + ' Requires 2 years of experience.'))
    runner.criteria.max_years_required = 3
    rows, summary = runner.run()
    assert [r['url'] for r in rows] == [opening(2).url]
    assert summary['overall']['good_saved'] == 1


def test_identical_cross_board_mirror_only_paid_once_but_another_site_survives(tmp_path):
    text = 'Develop enterprise data products and train customer teams. ' * 30
    runner = search(tmp_path, opening(1, description=text),
                    opening(2, company='Alternate employer', description=text.upper()),
                    opening(3, company='Second site', location='Chicago, IL', description=text))
    rows, summary = runner.run()
    assert len(rows) == summary['overall']['good_saved'] == 2


def test_search_never_uses_model_even_with_historical_target(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail('Unexpected model call')

    monkeypatch.setattr(Demo, 'generate', unexpected)
    runner = search(tmp_path, opening(1), opening(2, title='Data Analyst II'), target_count=5)
    rows, summary = runner.run()
    assert len(rows) == 2
    assert summary['overall']['judged'] == summary['overall']['llm_usd'] == 0
    assert all(r['company_history_tags'] == [] for r in rows)
    assert all(r['rule_reasons'] for r in rows)


def test_locally_scored_run_keeps_each_distinct_role_and_skips_all_model_calls(tmp_path):
    Store(tmp_path).put('candidate', 'settings', 'weekly_target', {'limit': 1400})
    jobs = [opening(n, title=f'Data Analyst Team {n}') for n in range(125)]
    runner = search(tmp_path, *jobs, jobs[0], target_count=0, apply_threshold=100)

    rows, summary = runner.run()
    assert len(rows) == summary['outcome']['saved'] == summary['overall']['passed_filter'] == len(jobs)
    assert summary['outcome']['judged'] == 0
    assert all(row['overall'] == row['score'] and row['scores'] is None and row['criteria_checks'] for row in rows)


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


def test_new_batch_counts_only_prior_applications_without_penalizing_company(tmp_path):
    from career_agent.finder.rule_profile import Profile

    prior = search(tmp_path, opening(1))
    (first,), _ = prior.run()
    prior.backlog.mark(first['id'], 'yes', '', 'applied')
    prior.store.put('candidate', 'application', 'linked', {
        'job': {'company': 'Orbit, Inc.'}, 'finder_id': first['id'], 'submitted_at': '2025-07-05'})
    prior.store.put('candidate', 'application', 'separate', {'job': {'company': 'Orbit'}, 'status': 'interview'})
    prior.store.put('candidate', 'application', 'draft', {'job': {'company': 'Orbit'}, 'status': 'dry_run_filled'})
    prior.store.put('other', 'application', 'submitted', {'job': {'company': 'Orbit'}, 'status': 'submitted'})
    runner = search(tmp_path, opening(2, title='Data Analyst II'), opening(3, company='Other'), rule_profile=Profile())
    rows, _ = runner.run()
    assert len(rows) == 2
    assert rows[0]['rule_rank'] == rows[1]['rule_rank']
    assert {row['company']: row['company_history_tags'] for row in rows} == {
        'Orbit': ['You’ve applied to this company 2 times'], 'Other': []}


def test_legacy_history_choices_keep_seen_jobs_and_allow_fresh_reposts_after_expiry(tmp_path):
    from datetime import date
    from career_agent.finder.rule_profile import Profile

    prior = search(tmp_path, opening(1, posted_at='2026-05-01'), opening(2, title='Data Analyst II'))
    prior.run()
    profile = Profile(skip=['seen', 'declined', 'applied'], company_history_tags=['seen_before'])
    later = search(tmp_path, opening(3, posted_at='2026-06-01'), rule_profile=profile, posted_within_days=7)
    later.today = date(2026, 6, 1)
    rows, _ = later.run()
    assert {row['url'] for row in rows} == {opening(2).url, opening(3).url}
    assert all(row['company_history_tags'] == [] for row in rows)


def test_location_ranking_keeps_remote_between_chicago_and_coastal_cities(tmp_path):
    from career_agent.finder.rule_profile import Profile

    profile = Profile(locations={'tiers': [['chicago_il'], ['remote_us'], ['san_francisco_bay_area', 'new_york_ny']]})
    locations = ['New York, NY', 'San Francisco, CA', 'Remote - US', 'Chicago, IL']
    jobs = [opening(n, company=f'Orbit {n}', location=location) for n, location in enumerate(locations, 1)]
    rows, _ = search(tmp_path, *jobs, rule_profile=profile).run()
    assert [row['location'] for row in rows] == ['Chicago, IL', 'Remote - US', 'New York, NY', 'San Francisco, CA']
    assert rows[2]['rule_rank'] == rows[3]['rule_rank']


def test_tiers_outrank_recency_unless_the_user_prioritizes_date(tmp_path):
    from datetime import date
    from career_agent.finder.rule_profile import Profile

    profile = Profile(locations={'tiers': [['city:Reno'], ['remote_us'], ['chicago_il']]})
    finder = search(tmp_path, opening(1, posted_at='2026-06-03'),
                    opening(2, company='Orbit Two', location='Remote', posted_at='2026-06-02'),
                    opening(3, company='Orbit Three', location='Reno, NV', posted_at='2026-06-01'),
                    rule_profile=profile)
    finder.today = date(2026, 6, 3)
    rows, _ = finder.run()
    assert [row['location'] for row in rows] == ['Reno, NV', 'Remote', 'Chicago']
    profile.ranking.order = ['newer_posting', 'location_tier']
    rows, _ = finder.backlog.rank(finder.criteria, finder.today)
    assert [row['location'] for row in rows] == ['Chicago', 'Remote', 'Reno, NV']


def test_legacy_preferences_file_can_supply_a_typed_profile_for_its_owner(tmp_path):
    import json
    from career_agent.finder.queue import engine_criteria, saved_settings

    store = Store(tmp_path)
    store.put('', 'workspace', 'private_profile', {'scope': 'owner'})
    rules = {'years': {'experience': 4, 'stretch': 2}, 'families': {'wanted': ['data_analyst']}}
    (tmp_path / 'finder-preferences.json').write_text(json.dumps({'criteria': rules}))
    settings = engine_criteria(saved_settings(store, 'owner'))
    assert settings.profile.years.experience == 4
    assert settings.profile.years.stretch == 2
    assert settings.target_roles and engine_criteria(saved_settings(store, 'other')).profile.years is None


def test_only_direct_employers_reach_finder_and_each_posting_day_sorts_separately(tmp_path):
    from datetime import date, timedelta

    today = date.today()
    finder = search(
        tmp_path,
        opening(1, company='Jobgether, Inc.'),
        opening(2, company='True Talent Solutions Partners'),
        opening(3, company='Lake Staffing'),
        opening(4, company='Unknown', description='Our client is seeking a Data Analyst.'),
        opening(5, company='Other', description='This position is listed on behalf of a partner company.'),
        opening(6, company='Archive'),
        opening(7, company='Earlier', posted_at=(today - timedelta(days=12)).isoformat()),
        opening(8, company='Campus Recruiting', posted_at=(today - timedelta(days=5)).isoformat(),
                description='We do not accept resumes from staffing agencies.'),
        opening(9, company='Consulting', posted_at=(today - timedelta(days=4)).isoformat(),
                description='Build tools on behalf of a client. Work with our client success managers.'),
        posted_within_days=None,
    )
    finder.today = today
    rows, summary = finder.run()
    assert [r['company'] for r in rows] == ['Consulting', 'Campus Recruiting', 'Earlier', 'Archive']
    assert summary['overall']['good_saved'] == 4
    assert summary['overall']['filter_rejects'] == 5

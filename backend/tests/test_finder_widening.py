import json

from career_agent.finder import seed_boards
from career_agent.finder.backlog import Backlog
from career_agent.finder.criteria import Criteria
from career_agent.finder.graph import requisition_key
from career_agent.finder.sources import BranchBudget
from career_agent.finder.widening import Rung, widen
from career_agent.store import Store


def test_history_uses_only_scoped_supported_employer_links(tmp_path, monkeypatch):
    store = Store(tmp_path)
    Backlog(store, 'me')
    with store.db() as db:
        for i, (scope, url) in enumerate([
            ('me', 'https://job-boards.greenhouse.io/Example/jobs/123'),
            ('other', 'https://job-boards.greenhouse.io/private/jobs/123'),
            ('me', 'https://jobs.lever.co.evil.invalid/acme/123'),
            ('me', 'https://jobs.eu.lever.co/europe/123'),
        ]):
            db.execute("""INSERT INTO finder_jobs(scope,run_id,canonical_url,company_key,route,posting,created_at)
                          VALUES (?, 'run', ?, ?, 'test', ?, 'today')""",
                       (scope, url, str(i), json.dumps({'employer_url': url})))
    path = tmp_path / 'seeds.txt'
    path.write_text('greenhouse:example\nlever:more\n')
    monkeypatch.setattr(seed_boards, 'SEED_FILE', path)
    boards = seed_boards.known_boards(store, 'me')
    assert seed_boards.load_seeds(known=boards, path=tmp_path / 'absent') == [
        ('greenhouse', 'Example'), ('lever', 'more')]


def test_seed_rate_limit_stops_only_affected_host(monkeypatch):
    monkeypatch.setattr(seed_boards, 'sleep', lambda _: None)
    calls = []

    def feed(ats, token):
        calls.append(token)
        return [], [{'reason': 'HTTP 429'}]

    source = seed_boards.SeedBoards(feed, [('lever', 'a'), ('lever', 'b'), ('ashby', 'c')])
    budget = BranchBudget(3, lambda: False, lambda *args, **kwargs: None)
    assert not list(source.search('Analyst', Criteria(enabled_routes=[]), budget))
    assert calls == ['a', 'c']


def test_workday_aliases_share_only_the_same_requisition():
    origin = 'https://test.wd5.myworkdayjobs.com'
    job = '/careers/job/Chicago/Analyst_R123'
    key = requisition_key(origin + job)
    assert key and key == requisition_key(origin + '/en-US' + job + '/apply')
    assert key != requisition_key(origin + job + '4')


def test_ladder_stops_at_first_sufficient_distinct_pool():
    base = Criteria(enabled_routes=[], locations=['Chicago'])
    steps = [Rung(city, base.model_copy(update={'locations': [city]})) for city in ['Chicago', 'NYC', 'Boston']]
    pools = {'Chicago': ['a', 'a'], 'NYC': ['a', 'b']}
    result = widen(2, steps, lambda criteria: pools[criteria.locations[0]])
    assert [(r.count, r.reached) for r in result] == [(1, False), (2, True)]
    assert not widen(3, steps[:2], lambda criteria: pools[criteria.locations[0]])[-1].reached
    assert base.locations == ['Chicago']


def test_dry_run_supports_both_board_routes(tmp_path):
    from career_agent.finder.runtime import run_finder

    criteria = Criteria(enabled_routes=['public_boards', 'ats_board_seed'], auto_apply_only=False,
                        target_roles=['Data Analyst'], locations=['Chicago'], target_count=1)
    rows, summary = run_finder(Store(tmp_path), 'demo', 'test', criteria, dry_run=True)
    assert len(rows) == 10 and summary['overall']['judged'] == 10
    assert all(row['rank_score'] == row['overall'] > 0 for row in rows)
    assert summary['overall']['cost_usd'] == 0
    assert {route: counts['good_saved'] for route, counts in summary['routes'].items()} == {
        'public_boards': 5, 'ats_board_seed': 5}
    assert set(summary['routes']) == set(criteria.enabled_routes)


def test_manual_only_search_explains_supported_board_conflict():
    import pytest

    settings = Criteria(enabled_routes=['public_boards'], target_roles=['Analyst'], locations=['Chicago'])
    with pytest.raises(ValueError, match='allow manual applications'):
        settings.validate_for_run()
    settings.enabled_routes.append('ats_board_seed')
    settings.validate_for_run()

"""Merged Freehire vacancies through discovery, saved settings and review."""
import json

import pytest

from career_agent.finder.backlog import Backlog, outside_review
from career_agent.finder.freehire import Freehire
from career_agent.finder.graph import Finder
from career_agent.finder.queue import Selections, review_criteria, save_settings
from career_agent.store import Store


def listing(code, description='Provide dental care.'):
    return dict(company='Birch', title='Dental Hygienist', location='Remote',
                countries=[code] if code else [], work_mode='remote',
                url='https://example.org/jobs/1', direct_apply=True, description=description)


def settings(store, *regions):
    selections = Selections(custom_roles=['Dental Hygienist'], workplace=['Remote'],
                            remote_regions=list(regions), auto_apply_only=False, routes=[Freehire.route])
    with store.db() as db:
        save_settings(db, 'test', selections)
    return review_criteria(store, 'test')


def discover(store, data, *regions):
    class Offline(Freehire):
        def read_page(self, *args):
            return json.dumps({'data': data})

    finder = Finder(store, 'test', 'first', settings(store, *regions), None,
                    {Freehire.route: Offline()}, facts=[])
    rows, _ = finder.run()
    assert len(rows) == 1
    return finder.today


@pytest.mark.parametrize('primary, other', [('CA', 'US'), ('US', 'CA')])
def test_merged_remote_vacancy_survives_region_switches(tmp_path, primary, other):
    store = Store(tmp_path)
    today = discover(store, [listing(primary, 'Provide dental care and patient education.'), listing(other)])
    backlog = Backlog(store, 'test')
    with store.db() as db:
        posting = json.loads(db.execute('SELECT posting FROM finder_jobs').fetchone()[0])
    for region in ('US', 'Canada', 'US'):
        criteria = settings(store, region)
        assert backlog.recheck(criteria, today, apply=True)[0]['reason'] is None
        row, = backlog.rank(criteria, today, skills=())[0]
        assert row['decision'] == 'keep'
        assert row['country_codes'] == ['us' if region == 'US' else 'ca']
        assert not row['eligibility_unverified']
        assert not outside_review(posting, criteria, today)
        assert ('United States' if region == 'US' else 'Canada') in row['match_reason']
    assert not backlog.rank(settings(store, 'France'), today, skills=())[0]


@pytest.mark.parametrize('restricted', ['CA', 'US'])
def test_alias_cannot_bypass_residence_requirement(tmp_path, restricted):
    store = Store(tmp_path)
    data = [listing(code, ('Provide dental care and patient education.' if code == 'CA' else 'Care.')
                    + (' Must reside in Canada.' if code == restricted else '')) for code in ('CA', 'US')]
    today = discover(store, data)
    backlog = Backlog(store, 'test')
    assert not backlog.rank(settings(store, 'US'), today, skills=())[0]
    assert backlog.rank(settings(store, 'Canada'), today, skills=())[0]


def test_unknown_location_flag_tracks_current_settings(tmp_path):
    store = Store(tmp_path)
    today = discover(store, [listing(None)], 'US')
    backlog = Backlog(store, 'test')
    for regions, expected in [((), False), (('US',), True)]:
        row, = backlog.rank(settings(store, *regions), today, skills=())[0]
        assert row['eligibility_unverified'] is expected

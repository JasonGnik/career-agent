"""Offline Finder rediscovery and automatic recheck recovery."""
import json

import pytest

from career_agent.apply_deck import saved_ids
from career_agent.finder.backlog import Backlog
from career_agent.finder.freehire import Freehire
from career_agent.finder.graph import Finder
from career_agent.finder.queue import Selections, review_criteria, save_settings
from career_agent.store import Store


COUNTRIES = {'US': 'the United States', 'CA': 'Canada'}


class Offline(Freehire):
    def read_page(self, *args):
        return json.dumps({'data': [
            dict(company='Birch', title='Dental Hygienist', location='Remote', countries=[code],
                 work_mode='remote', url='https://example.org/jobs/1', direct_apply=True,
                 description=f'Applicants must reside in {country}.' + (' Evening shifts available.' if code == 'CA' else ''))
            for code, country in COUNTRIES.items()]})


def settings(store, *regions):
    criteria = Selections(custom_roles=['Dental Hygienist'], workplace=['Remote'], remote_regions=list(regions),
                          auto_apply_only=False, routes=[Freehire.route])
    with store.db() as db:
        save_settings(db, 'test', criteria)
    return review_criteria(store, 'test')


def discover(store, run, *regions):
    finder = Finder(store, 'test', run, settings(store, *regions), None, {Freehire.route: Offline()}, facts=[])
    rows, _ = finder.run()
    return finder.today, rows


def stored(store):
    with store.db() as db:
        row, = db.execute('SELECT * FROM finder_jobs')
    return dict(row)


def test_each_copy_uses_its_own_residency_requirement(tmp_path):
    store = Store(tmp_path)
    today, (first,) = discover(store, 'world')
    backlog = Backlog(store, 'test')
    for region, code in [('US', 'US'), ('Canada', 'CA'), ('US', 'US')]:
        criteria = settings(store, region)
        assert backlog.recheck(criteria, today, apply=True)[0]['reason'] is None
        row, = backlog.rank(criteria, today, skills=())[0]
        assert row['id'] == first['id']
        assert row['decision'] == 'keep'
        assert row['country_codes'] == [code.lower()]
        assert COUNTRIES[code] in row['description']


@pytest.mark.parametrize('initial,other', [('US', 'Canada'), ('Canada', 'US')])
@pytest.mark.parametrize('saved', [False, True])
def test_broader_rediscovery_enriches_existing_url_once(tmp_path, initial, other, saved):
    store = Store(tmp_path)
    today, (row,) = discover(store, 'first', initial)
    if saved:
        Backlog(store, 'test').mark(row['id'], 'yes', 'Call on Monday', status='saved')
    before = stored(store)
    assert not json.loads(before.pop('posting'))['source_aliases']
    discover(store, 'world')
    discover(store, 'again')
    store = Store(tmp_path)
    after = stored(store)
    assert len(json.loads(after.pop('posting'))['source_aliases']) == 1
    assert before == after
    criteria = settings(store, other)
    assert saved_ids(store, 'test', include_new=True, as_of=today) == [row['id']]
    ranked, _ = Backlog(store, 'test').rank(criteria, today, skills=())
    assert [r['id'] for r in ranked] == ([] if saved else [row['id']])


@pytest.mark.parametrize('history', ['rank', 'recheck', 'rediscovery', 'no', 'applied', 'weekly', 'card', 'label'])
def test_only_automatic_skips_recover(tmp_path, history):
    store = Store(tmp_path)
    today, (row,) = discover(store, 'first', 'US')
    backlog = Backlog(store, 'test')
    job_id = row['id']
    backlog.recheck(settings(store, 'Canada'), today, apply=True)
    assert stored(store)['status'] == 'skipped'
    if history == 'no':
        backlog.mark(job_id, 'no', 'recheck: user note')
    elif history == 'applied':
        backlog.mark(job_id, 'yes', 'Applied', status='applied')
    elif history == 'weekly':
        with store.db() as db:
            db.execute("INSERT INTO weekly_picks VALUES ('test','2026-12-14',?)", (job_id,))
    elif history == 'card':
        store.put('test', 'apply_card', f'finder-{job_id}', {'finder_id': job_id})
    elif history == 'label':
        store.put('test', 'eval_label', str(job_id), {'label': 'no'})
    before = stored(store)
    criteria = settings(store)
    if history == 'recheck':
        backlog.recheck(criteria, today, apply=True)
        assert stored(store)['status'] == 'new'
    elif history != 'rank':
        discover(store, 'world')
    rows, _ = backlog.rank(criteria, today, skills=())
    if history in ('rank', 'recheck', 'rediscovery'):
        assert [r['id'] for r in rows] == [job_id]
        assert stored(store)['status'] == 'new'
        if history == 'rediscovery':
            assert backlog.rank(settings(store, 'Canada'), today, skills=())[0]
    else:
        assert not rows
        assert stored(store) == before


def test_recheck_preserves_notes_on_unread_jobs(tmp_path):
    store = Store(tmp_path)
    today, (row,) = discover(store, 'first', 'US')
    backlog = Backlog(store, 'test')
    backlog.mark(row['id'], None, 'Review next week')
    before = stored(store)
    backlog.recheck(settings(store, 'Canada'), today, apply=True)
    assert not backlog.rank(settings(store, 'Canada'), today, skills=())[0]
    assert stored(store) == before

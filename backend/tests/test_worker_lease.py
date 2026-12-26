"""Offline OS lease tests; no daemon, browser, or provider is started."""
import fcntl
import pytest
from career_agent.store import Store
from career_agent.worker import tick

SCOPE='local-candidate'


def assert_lease_available(store):
    with (store.app_path.parent/'worker.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)


@pytest.mark.parametrize('paused',[False,True])
def test_idle_or_paused_daemon_releases_execution_lease(tmp_path,paused):
    s=Store(tmp_path);s.start_experiment_budget(1)
    if paused:s.pause_experiment_budget('operator pause')
    with (tmp_path/'worker-owner.lock').open('a') as owner:
        fcntl.flock(owner,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert tick(s,recover=True)==(False,True)
        assert_lease_available(s)
        assert tick(s)==(False,True)
        assert_lease_available(s)


def test_active_generic_run_excludes_journey_until_execution_finishes(tmp_path,monkeypatch):
    s=Store(tmp_path);s.start_experiment_budget(1)
    rid=s.enqueue(SCOPE,{'source':'web','mode':'anthropic','max_results':1})
    def execute(store,run):
        assert run['id']==rid
        with pytest.raises(BlockingIOError):assert_lease_available(store)
        store.finish(SCOPE,rid,'completed',{})
    monkeypatch.setattr('career_agent.worker.execute',execute)
    assert tick(s)==(True,True)
    assert_lease_available(s)


def test_active_journey_excludes_generic_claim_and_recovery(tmp_path):
    s=Store(tmp_path);s.start_experiment_budget(1)
    rid=s.enqueue(SCOPE,{'source':'web','mode':'anthropic','max_results':1})
    with (tmp_path/'worker.lock').open('a') as journey:
        fcntl.flock(journey,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert tick(s,recover=True)==(False,False)
        assert s.runs(SCOPE)[0]['status']=='queued'
    assert_lease_available(s)


def test_recovery_interrupts_only_generic_runs_and_preserves_journey_children(tmp_path):
    s=Store(tmp_path);s.start_experiment_budget(1);s.pause_experiment_budget('test')
    parent=s.enqueue(SCOPE,{'source':'web','mode':'anthropic','max_results':1})
    s.finish(SCOPE,parent,'running',{'journey_id':'explicit'})
    child=s.enqueue(SCOPE,{'source':'web','mode':'anthropic','max_results':1})
    s.finish(SCOPE,child,'running',{'agent':'writing','parent_run_id':parent})
    generic=s.enqueue(SCOPE,{'source':'web','mode':'anthropic','max_results':1})
    s.finish(SCOPE,generic,'running',{})
    assert tick(s,recover=True)==(False,True)
    status={r['id']:r['status'] for r in s.runs(SCOPE)}
    assert status=={parent:'running',child:'running',generic:'interrupted'}
    assert_lease_available(s)


def test_failure_releases_lease_and_next_start_recovers_checkpoint(tmp_path,monkeypatch):
    s=Store(tmp_path);s.start_experiment_budget(1)
    rid=s.enqueue(SCOPE,{'source':'web','mode':'anthropic','max_results':1})
    def die(*args):raise RuntimeError('simulated process exit')
    monkeypatch.setattr('career_agent.worker.execute',die)
    with pytest.raises(RuntimeError):tick(s)
    assert_lease_available(s)
    assert tick(s,recover=True)==(False,True)
    assert next(r for r in s.runs(SCOPE) if r['id']==rid)['status']=='interrupted'


def test_launched_journey_waits_for_active_stage_then_runs_without_manual_retry(tmp_path,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from test_workflow_batch import setup
    from career_agent.journeys import create,run
    s,calls=setup(tmp_path,monkeypatch,count=1)
    j=create(s,'web',cover_letter=False)
    waiting=Event()
    def dispatch():
        waiting.set()
        return run(s,j['id'])
    with ThreadPoolExecutor(max_workers=1) as executor:
        with (tmp_path/'worker.lock').open('a') as active_stage:
            fcntl.flock(active_stage,fcntl.LOCK_EX|fcntl.LOCK_NB)
            future=executor.submit(dispatch)
            assert waiting.wait(2)
            assert not future.done() and calls==[]
        assert future.result(timeout=5)['status']=='ready_for_review'
    assert calls==['discovery','0']


def test_orphaned_queued_journey_does_not_starve_generic_work(tmp_path,monkeypatch):
    s=Store(tmp_path);s.start_experiment_budget(1)
    s.put(SCOPE,'journey','orphan',{'status':'queued','run_ids':[]})
    rid=s.enqueue(SCOPE,{'source':'web','mode':'anthropic','max_results':1})
    monkeypatch.setattr('career_agent.worker.execute',lambda store,r:store.finish(SCOPE,r['id'],'completed',{}))
    assert tick(s)==(True,True)
    from career_agent.journeys import view
    assert view(s,s.get(SCOPE,'journey','orphan'))['can_resume'] is True
    with (tmp_path/'worker.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert view(s,s.get(SCOPE,'journey','orphan'))['can_resume'] is False


@pytest.mark.parametrize('workday', [False, True])
def test_fill_burst_leaves_excess_queued_and_allows_preparation(tmp_path, monkeypatch, workday):
    from threading import Event
    from career_agent import apply_deck, worker

    store = Store(tmp_path)
    started, release, prepared = Event(), Event(), Event()
    pool = worker.FillPool()
    monkeypatch.setattr(worker, '_fills', pool)

    def execute(store, run):
        if run['payload']['stage'] == 'prepare':
            prepared.set()
        else:
            started.set()
            release.wait(10)
        store.finish(SCOPE, run['id'], 'completed', {})

    monkeypatch.setattr(apply_deck, 'execute_deck', execute)
    try:
        for job_id in range(5):
            store.put(SCOPE, 'apply_card', f'finder-{job_id}',
                      dict(authorized_submit=True, workday_on_approval=workday))
            with store.db() as db:
                apply_deck.queue(db, SCOPE, job_id, 'fill', False)
        with store.db() as db:
            apply_deck.queue(db, SCOPE, 5, 'prepare', False, priority=False)
        for _ in range(3):
            assert tick(store, keep_tabs=True)[0]
        assert started.wait(2) and prepared.is_set()
        statuses = sorted(run['status'] for run in store.runs(SCOPE) if run['stage'] == 'fill')
        assert statuses == ['queued'] * 3 + ['running'] * 2
    finally:
        release.set()
        pool.stop(store)

from career_agent.store import Store, now


def queued(store):
    with store.db() as db:
        db.execute('INSERT INTO runs VALUES (?,?,?,?,?)', ('run', 's', 'queued', '{}', now()))


def test_paused_budget_preserves_unstarted_queue(tmp_path):
    store = Store(tmp_path)
    store.start_experiment_budget(1)
    queued(store)
    charge = store.reserve('s', 'prior-run', .1, 5, 1)
    store.pause_experiment_budget('Uncertain provider charge')
    assert store.claim() is None
    assert store.runs('s')[0]['status'] == 'queued'
    assert store.run_cost('s', 'run')['charges'] == []
    assert store.run_cost('s', 'prior-run')['charges'][0]['id'] == charge


def test_exhausted_budget_preserves_queue_but_active_allowance_claims(tmp_path):
    store = Store(tmp_path)
    store.start_experiment_budget(1)
    queued(store)
    charge = store.reserve('s', 'prior-run', 1, 5, 1)
    store.settle('s', charge, 1)
    assert store.claim() is None
    assert store.runs('s')[0]['status'] == 'queued'
    other = Store(tmp_path / 'active')
    other.start_experiment_budget(1)
    queued(other)
    assert other.claim()['id'] == 'run'

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from career_agent.store import Store


def test_concurrent_updates_preserve_every_run_field(tmp_path):
    store = Store(tmp_path)
    run_id = store.enqueue('local', {})
    writers = Barrier(6)

    def update(index):
        writers.wait(timeout=10)
        store.finish('local', run_id, 'running', {str(index): [index, None]})

    with ThreadPoolExecutor(max_workers=writers.parties) as pool:
        list(pool.map(update, range(writers.parties)))
    run = store.get_run('local', run_id)
    assert [run.get(str(i)) for i in range(writers.parties)] == [[i, None] for i in range(writers.parties)]

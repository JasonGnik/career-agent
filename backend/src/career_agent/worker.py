"""One daemon, with a shared execution lease released between queue turns.

The daemon-owner lock protects startup recovery. The separate worker.lock is held
only while recovering/advancing/executing, so explicit journeys can run while the
daemon is idle or paused. Approved Workday tabs remain available between queue turns.
"""
import fcntl
import os
import time
from threading import Thread
from pathlib import Path
from .store import Store
from .finder.queue import execute_finder
from .harness import execute
from .research import execute_research
from .writing import execute_writing
from .campaigns import advance_campaigns


def tick(store, *, recover=False, keep_tabs=False):
    """Run at most one generic queued stage; never wait while holding the lease.

    Returns (executed, recovery_finished). A busy journey leaves recovery pending.
    """
    budget = store.experiment_budget()
    paused = budget and (budget['status'] == 'paused' or budget['remaining_usd'] <= 0)
    with (store.app_path.parent / 'worker.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False, not recover
        if recover:
            store.recover()
        # A queued record alone is not a live owner (launch may have crashed).
        # Only the execution lease excludes this worker, so orphaned records
        # cannot starve unrelated generic preparation work.
        if not paused:
            advance_campaigns(store)
        run = store.claim()
        if not run:
            from .apply_deck import auto_accept_next
            return (False if paused else auto_accept_next(store)), True
        agent = run['payload'].get('agent', 'opportunity')
        if agent == 'opportunity':
            execute(store, run)
        elif agent == 'finder':
            execute_finder(store, run)
        elif agent == 'apply_deck':
            from .apply_deck import execute_deck
            payload = run['payload']
            card = store.get(run['scope'], 'apply_card', f"finder-{payload['finder_id']}") if keep_tabs and payload['stage'] == 'fill' else None
            if card and card.get('workday_on_approval'):
                Thread(target=execute_deck, args=(store, run), name='workday-' + run['id'], daemon=True).start()
            else:
                execute_deck(store, run)
        elif agent == 'writing':
            execute_writing(store, run)
        else:
            execute_research(store, run)
        return True, True


def main():
    root = Path(os.getenv('CAREER_DATA_DIR', Path(__file__).resolve().parents[3] / '.data'))
    store = Store(root)
    with (root / 'worker-owner.lock').open('a') as owner:
        try:
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit('A local worker is already running')
        print('Shared agent worker ready', flush=True)
        recovery_pending = True
        while True:
            executed, recovered = tick(store, recover=recovery_pending, keep_tabs=True)
            recovery_pending = not recovered
            if not executed:
                time.sleep(0.5)


if __name__ == '__main__':
    main()

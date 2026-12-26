"""One daemon, with a shared execution lease released between queue turns.

The daemon-owner lock protects startup recovery. The separate worker.lock is held
only while recovering/advancing/executing, so explicit journeys can run while the
daemon is idle or paused. Approved Workday tabs remain available between queue turns.
"""
from .file_io import lock_exclusive
import os
import signal
import time
from contextlib import nullcontext
from threading import Event, Lock, Thread
from pathlib import Path
from .store import Store
from .form_retry import recover_preparations
from .recruiter_lookup import run_worker as run_recruiter_worker
from .provider_retry import draft, queue_existing_drafts
from .finder.card_extract import prepare_summaries
from .finder.queue import execute_finder, maintain_pools
from .harness import execute
from .research import execute_research
from .writing import execute_writing
from .campaigns import advance_campaigns
from .memory_maintenance import maintain_due
from .gmail_receipts import watch_receipts


def tick(store, *, recover=False, keep_tabs=False):
    """Run one queued stage and service incoming approvals during Finder.

    Returns (executed, recovery_finished). A busy journey leaves recovery pending.
    """
    budget = store.experiment_budget()
    paused = budget and (budget['status'] == 'paused' or budget['remaining_usd'] <= 0)
    with (store.app_path.parent / 'worker.lock').open('a', encoding='utf-8') as lock:
        try:
            lock_exclusive(lock, blocking=False)
        except BlockingIOError:
            return False, not recover
        if recover:
            store.recover()
            recover_preparations(store)
        # A queued record alone is not a live owner (launch may have crashed).
        # Only the execution lease excludes this worker, so orphaned records
        # cannot starve unrelated generic preparation work.
        run = _fills.claim(store, priority_only=True)
        if not run:
            if not paused and not _fills.stopping.is_set():
                advance_campaigns(store)
            run = _fills.claim(store)
        if not run:
            from .apply_deck import auto_accept_next
            if paused or _fills.stopping.is_set() or _fills.full() or os.getenv('CAREER_ISOLATED_PROFILE') == '1':
                return False, True
            return auto_accept_next(store), True
        agent = run['payload'].get('agent', 'opportunity')
        if agent == 'opportunity':
            execute(store, run)
        elif agent == 'finder':
            if keep_tabs:
                # Keep the execution lease while the daemon serves approvals during discovery.
                search = Thread(target=execute_finder, args=(store, run), daemon=True)
                search.start()
                while search.is_alive() and not _fills.stopping.is_set():
                    if urgent := _fills.claim(store, priority_only=True):
                        execute_application(store, urgent, keep_tabs)
                    else:
                        search.join(timeout=0.5)
            else:
                execute_finder(store, run)
        elif agent in ('apply_deck', 'draft_answers'):
            execute_application(store, run, keep_tabs)
        elif agent == 'writing':
            execute_writing(store, run)
        else:
            execute_research(store, run)
        return True, True


class FillPool:
    """The daemon is the sole dispatcher. Excess fills stay in SQLite."""

    def __init__(self):
        self.active = {}
        self.profile = Lock()
        self.stopping = Event()

    def full(self):
        return len(self.active) >= 2

    def claim(self, store, *, priority_only=False):
        if self.stopping.is_set():
            return None
        self.active = {rid: task for rid, task in self.active.items() if task.is_alive()}
        return store.claim(priority_only=priority_only, skip_fills=self.full())

    def start(self, store, run, *, private_context):
        from .apply_deck import execute_deck

        def fill():
            with nullcontext() if private_context else self.profile:
                if not self.stopping.is_set():
                    execute_deck(store, run)

        task = Thread(target=fill, name='fill-' + run['id'], daemon=True)
        self.active[run['id']] = task
        task.start()

    def stop(self, store):
        self.stopping.set()
        deadline = time.monotonic() + 1
        for task in self.active.values():
            if task.is_alive():
                task.join(max(0, deadline - time.monotonic()))
        with store.db() as db:
            db.executemany("UPDATE runs SET status='interrupted' WHERE id=? AND status='running'",
                           [(rid,) for rid in self.active])


_fills = FillPool()


def execute_application(store, run, keep_tabs):
    if run['payload']['agent'] == 'draft_answers':
        try:
            draft(store, run['scope'], run['payload']['finder_id'], run)
        except Exception as exc:
            store.finish(run['scope'], run['id'], 'failed', {'summary': f'Draft failed ({type(exc).__name__})'})
        return
    from .apply_deck import execute_deck
    payload = run['payload']
    card = store.get(run['scope'], 'apply_card', f"finder-{payload['finder_id']}") if keep_tabs and payload['stage'] == 'fill' else None
    if card and (card.get('workday_on_approval') or card.get('authorized_submit')):
        _fills.start(store, run, private_context=card.get('workday_on_approval'))
    else:
        execute_deck(store, run)


def main():
    root = Path(os.getenv('CAREER_DATA_DIR', Path(__file__).resolve().parents[3] / '.data'))
    store = Store(root)
    with (root / 'worker-owner.lock').open('a', encoding='utf-8') as owner:
        try:
            lock_exclusive(owner, blocking=False)
        except BlockingIOError:
            raise SystemExit('A local worker is already running')
        stop_background = _fills.stopping
        Thread(target=prepare_summaries, args=(store, stop_background), name="card-summaries", daemon=True).start()
        Thread(target=run_recruiter_worker, args=(store, 'local-candidate', stop_background),
               name='recruiter-lookup', daemon=True).start()
        Thread(target=watch_receipts, args=(store, 'local-candidate', stop_background),
               name='gmail-receipts', daemon=True).start()
        print('Shared agent worker ready', flush=True)
        recovery_pending = True
        next_draft_check = 0
        next_maintenance_check = 0
        try:
            while not stop_background.is_set():
                executed, recovered = tick(store, recover=recovery_pending, keep_tabs=True)
                recovery_pending = not recovered
                if not executed and not stop_background.is_set():
                    if recovered and time.monotonic() >= next_draft_check:
                        queue_existing_drafts(store)
                        next_draft_check = time.monotonic() + 30
                    if time.monotonic() >= next_maintenance_check:
                        maintain_due(store)
                        maintain_pools(store)
                        next_maintenance_check = time.monotonic() + 300
                    time.sleep(0.5)
        finally:
            _fills.stop(store)


if __name__ == '__main__':
    def terminate(*_):
        _fills.stopping.set()

    signal.signal(signal.SIGTERM, terminate)
    signal.signal(signal.SIGINT, terminate)
    main()

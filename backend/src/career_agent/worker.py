"""One daemon, with a shared execution lease released between queue turns.

The daemon-owner lock protects startup recovery. The separate worker.lock is held
only while recovering/advancing/executing, so explicit journeys can run while the
daemon is idle or paused. Approved Workday tabs remain available between queue turns.
"""
from .file_io import lock_exclusive
import os
import time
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
        run = store.claim(priority_only=True)
        if not run:
            if not paused:
                advance_campaigns(store)
            run = store.claim()
        if not run:
            from .apply_deck import auto_accept_next
            if paused or os.getenv('CAREER_ISOLATED_PROFILE') == '1':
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
                while search.is_alive():
                    if urgent := store.claim(priority_only=True):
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


_browser_profile = Lock()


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
    if card and card.get('workday_on_approval'):
        Thread(target=execute_deck, args=(store, run), name='workday-' + run['id'], daemon=True).start()
    elif card and card.get('authorized_submit'):
        def run_approved():
            with _browser_profile:
                execute_deck(store, run)

        Thread(target=run_approved, name='approved-' + run['id'], daemon=True).start()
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
        stop_background = Event()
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
            while True:
                executed, recovered = tick(store, recover=recovery_pending, keep_tabs=True)
                recovery_pending = not recovered
                if not executed:
                    if recovered and time.monotonic() >= next_draft_check:
                        queue_existing_drafts(store)
                        next_draft_check = time.monotonic() + 30
                    if time.monotonic() >= next_maintenance_check:
                        maintain_due(store)
                        maintain_pools(store)
                        next_maintenance_check = time.monotonic() + 300
                    time.sleep(0.5)
        finally:
            stop_background.set()


if __name__ == '__main__':
    main()

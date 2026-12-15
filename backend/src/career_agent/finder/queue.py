"""Finder jobs in the shared worker queue. Inputs are frozen at enqueue time."""
import json

from ..store import ident, now
from ..profile_facts import _replace
from ..config import settings as provider_settings
from ..providers import ProviderLimit
from ..provider_retry import retry
from .criteria import Criteria
from .options import DEFAULT_POSTED_WITHIN_DAYS, ROUTES, UI_LIMITS, Selections, derive
from .sources import DOMAINS, MyGreenhouse
from .runtime import require_live, run_live


def saved_settings(store, scope):
    return parse_settings(store.get(scope, 'settings', 'finder_criteria'))


def review_criteria(store, scope):
    saved = store.get(scope, 'settings', 'finder_criteria')
    if saved is None:
        return Criteria(enabled_routes=[], posted_within_days=DEFAULT_POSTED_WITHIN_DAYS)
    return engine_criteria(parse_settings(saved))


def parse_settings(saved):
    if not saved:
        return Selections(remote_regions=[], auto_apply_only=False, posted_within_days=DEFAULT_POSTED_WITHIN_DAYS, preferred_posting_days=7)
    if 'selections' in saved:
        return Selections.model_validate(saved['selections'])
    data = saved['criteria']
    routes = [r for r in data['enabled_routes'] if r in ROUTES or r == MyGreenhouse.route]
    return Criteria.model_validate({**data, 'enabled_routes': routes})


def stored_settings(value):
    key = 'selections' if isinstance(value, Selections) else 'criteria'
    return {key: value.model_dump()}


def save_settings(db, scope, settings):
    stamp = now()
    payload = stored_settings(settings)
    db.execute('''INSERT INTO records VALUES (?,?,?,?,?) ON CONFLICT(scope,kind,id)
                  DO UPDATE SET payload=excluded.payload''',
               (scope, 'settings', 'finder_criteria', json.dumps(payload), stamp))
    key = 'criteria.finder'
    last = db.execute("SELECT value FROM profile_facts WHERE scope=? AND key=? AND status='active'",
                      (scope, key)).fetchone()
    if not last or json.loads(last['value']) != payload:
        _replace(db, scope, dict(key=key, category='criteria', value=payload, source_kind='user_edit',
                                 source_ref='settings/finder_criteria', quote='Saved Finder criteria',
                                 confidence=1.0, status='active'), stamp)


def engine_criteria(value):
    if isinstance(value, Selections):
        return derive(value)
    # Older API records can also contain engine-level rules from the retired controls.
    return value.model_copy(update={**UI_LIMITS, 'candidate_notes': '', 'dealbreakers': [], 'must_have_keywords': [],
                                    'preference_checks': [], 'selection_guidance': []})


def enqueue(store, scope, submitted=None):
    settings = submitted or saved_settings(store, scope)
    criteria = engine_criteria(settings)
    require_live(criteria.enabled_routes)
    budget = store.experiment_budget()
    if DOMAINS.keys() & criteria.enabled_routes and budget and (budget['status'] == 'paused' or budget['remaining_usd'] <= 0):
        raise ValueError('Shared experiment allowance paused or exhausted')
    criteria.validate_for_run()
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("""UPDATE runs SET status='interrupted' WHERE scope=? AND status='queued'
            AND json_extract(payload,'$.agent')='finder' AND json_extract(payload,'$.retry_provider')!=?""",
            (scope, provider_settings()['CAREER_MODEL_PROVIDER']))
        active = db.execute("""SELECT id FROM runs WHERE scope=? AND status IN ('queued','running')
            AND json_extract(payload,'$.agent')='finder' AND coalesce(json_extract(payload,'$.dry_run'),0)=0""",
                            (scope,)).fetchone()
        if active:
            return active['id']
        if submitted is not None:
            save_settings(db, scope, criteria if isinstance(settings, Criteria) else settings)
        run_id = ident()
        payload = {'agent': 'finder', 'result_type': 'finder', 'criteria': criteria.model_dump(),
                   'summary': 'Waiting for the local worker'}
        if isinstance(settings, Selections):
            payload['selections'] = settings.model_dump()
        db.execute('INSERT INTO runs VALUES (?,?,?,?,?)', (run_id, scope, 'queued', json.dumps(payload), now()))
    return run_id


def latest_run(db, scope):
    return db.execute("""SELECT id,status FROM runs WHERE scope=? AND json_extract(payload,'$.agent')='finder'
        AND coalesce(json_extract(payload,'$.dry_run'),0)=0 ORDER BY created_at DESC, id DESC LIMIT 1""",
                      (scope,)).fetchone()


def execute_finder(store, run):
    payload, scope, run_id = run['payload'], run['scope'], run['id']
    provider = provider_settings()['CAREER_MODEL_PROVIDER']
    try:
        if payload.get('dry_run'):  # A demo left queued by an older UI must never become a paid run.
            store.finish(scope, run_id, 'interrupted', {'summary': 'Legacy demo closed.'})
            return
        if payload.get('retry_provider') and payload['retry_provider'] != provider:
            raise ValueError('Provider changed. Start a new search.')
        _, summary = run_live(store, scope, run_id, Criteria.model_validate(payload['criteria']))
        reason = summary['stop_reason']
        status = {'budget_stop': 'partial', 'failed': 'failed'}.get(reason, 'completed')
        message = {'budget_stop': 'Search paused before the next paid request. Check the budget and provider status.',
                   'failed': 'Search stopped after a provider or source error. Check the run trace.'}.get(
                       reason, reason.replace('_', ' '))
        if warning := summary.get('warning'):
            if status == 'completed':
                status, message = 'partial', warning
            else:
                message += ' ' + warning
    except ProviderLimit as exc:
        retry(store, scope, run_id, payload, exc, provider)
        status, message = 'queued', ''
    except ValueError as exc:
        status, message = 'failed', str(exc)
    except Exception as exc:
        # Keep the shared daemon available for the next job. Raw transport errors may be private.
        status, message = 'failed', f'Finder stopped ({type(exc).__name__})'
    # Already-discovered jobs can survive even a partial search. Prepare them independently of the browser.
    updates = {}
    from ..apply_deck import queue_found_jobs
    try:
        selection = queue_found_jobs(store, scope, run_id=run_id)
        if selection:
            updates['preparation'] = dict(found=selection['total'], picked=len(selection['picked']))
    except Exception:
        # Keep the search outcome and the daemon. Application review can queue any remaining rows.
        if status == 'completed':
            status = 'partial'
        message += ' Open Application review to retry preparation.'
    if status != 'queued':
        store.finish(scope, run_id, status, {'summary': message, **updates})

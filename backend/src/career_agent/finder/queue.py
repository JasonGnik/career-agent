"""Finder jobs in the shared worker queue. Inputs are frozen at enqueue time."""
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from ..store import ident, now
from ..config import settings as provider_settings
from ..providers import ProviderLimit
from ..provider_retry import retry
from .criteria import Criteria, upgrade_saved_routes
from .options import DEFAULT_CITIES, DEFAULT_POSTED_WITHIN_DAYS, ROUTES, UI_LIMITS, Selections, derive, with_profile
from .sources import MyGreenhouse
from .pool import active_ids, pool_target, progress_count
from .preferences import private_preferences
from .runtime import require_live, require_profile, run_live
from .searches import DEFAULT_SEARCH, setting_key


def saved_settings(store, scope, search_id=DEFAULT_SEARCH):
    settings = parse_settings(store.get(scope, 'settings', setting_key('finder_criteria', search_id)))
    if settings.rule_profile is None:
        private = private_preferences(store, scope)
        if private and private.rule_profile:
            if isinstance(settings, Selections):
                data = settings.model_dump(exclude={'family_mode'})
                return Selections.model_validate({**data, 'rule_profile': private.rule_profile})
            settings = settings.model_copy(update={'rule_profile': private.rule_profile})
    return settings


def parse_settings(saved):
    if not saved:
        return Selections(cities=list(DEFAULT_CITIES), posted_within_days=DEFAULT_POSTED_WITHIN_DAYS, preferred_posting_days=7)
    if 'selections' in saved:
        return Selections.model_validate(upgrade_saved_routes(saved['selections']),
                                         context={'from_interview': saved.get('from_interview')})
    data = upgrade_saved_routes(saved['criteria'])
    routes = [r for r in data['enabled_routes'] if r in ROUTES or r == MyGreenhouse.route]
    return Criteria.model_validate({**data, 'enabled_routes': routes})


def stored_settings(value):
    key = 'selections' if isinstance(value, Selections) else 'criteria'
    return {key: value.model_dump()}


def engine_criteria(value):
    if isinstance(value, Selections):
        return derive(value)
    if value.rule_profile:
        value = with_profile(value, value.rule_profile)
    # Older API records can also contain engine-level rules from the retired controls.
    return value.model_copy(update={**UI_LIMITS, 'candidate_notes': '', 'dealbreakers': [], 'must_have_keywords': [],
                                    'preference_checks': [], 'selection_guidance': []})


def enqueue(store, scope, submitted=None, *, search_id=DEFAULT_SEARCH, scheduled_at=None, replace_missing=False):
    require_profile(store, scope)
    settings = submitted or saved_settings(store, scope, search_id)
    criteria = engine_criteria(settings)
    require_live()
    budget = store.experiment_budget()
    if budget and (budget['status'] == 'paused' or budget['remaining_usd'] <= 0):
        raise ValueError('Shared experiment allowance paused or exhausted')
    criteria.validate_for_run()
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("""UPDATE runs SET status='interrupted' WHERE scope=? AND status='queued'
            AND json_extract(payload,'$.agent')='finder' AND json_extract(payload,'$.retry_provider')!=?""",
            (scope, provider_settings()['CAREER_MODEL_PROVIDER']))
        active = db.execute("""SELECT id, payload FROM runs WHERE scope=? AND status IN ('queued','running')
            AND json_extract(payload,'$.agent')='finder' AND coalesce(json_extract(payload,'$.dry_run'),0)=0
            AND coalesce(json_extract(payload,'$.search_id'),'default')=?""", (scope, search_id)).fetchone()
        if active:
            if submitted is not None:
                running = json.loads(active['payload'])
                if (running['criteria'] != criteria.model_dump(mode='json')
                        or isinstance(settings, Selections) and running.get('selections') != settings.model_dump(mode='json')):
                    raise ValueError('A search with different filters is already running. Your changes were not applied.')
            return active['id']
        instant = scheduled_at or datetime.now(timezone.utc)
        day = instant.astimezone(ZoneInfo(store.preferences(scope)['timezone'])).date().isoformat()
        already_ran = db.execute("""SELECT 1 FROM runs WHERE scope=?
            AND json_extract(payload,'$.agent')='finder'
            AND coalesce(json_extract(payload,'$.search_id'),'default')=?
            AND json_extract(payload,'$.discovery_day')=?""", (scope, search_id, day)).fetchone()
        if scheduled_at is not None and already_ran and not replace_missing:
            return None
        if submitted is not None:
            db.execute("""INSERT INTO records VALUES (?,?,?,?,?) ON CONFLICT(scope,kind,id)
                          DO UPDATE SET payload=excluded.payload""", (scope, 'settings', setting_key('finder_criteria', search_id),
                          json.dumps(stored_settings(criteria if isinstance(settings, Criteria) else settings)), now()))
        run_id = ident()
        payload = {'agent': 'finder', 'result_type': 'finder', 'search_id': search_id,
                   'pool_target': pool_target(db, scope, search_id), 'criteria': criteria.model_dump(),
                   'summary': 'Waiting for the local worker'}
        if not already_ran:
            payload['discovery_day'] = day
        if isinstance(settings, Selections):
            payload['selections'] = settings.model_dump()
        db.execute('INSERT INTO runs VALUES (?,?,?,?,?)', (run_id, scope, 'queued', json.dumps(payload), now()))
    return run_id


def latest_run(db, scope, search_id=DEFAULT_SEARCH):
    row = db.execute("""SELECT id,status,json_extract(payload,'$.pool_target') AS target_count
        FROM runs WHERE scope=? AND json_extract(payload,'$.agent')='finder'
        AND coalesce(json_extract(payload,'$.dry_run'),0)=0
        AND json_extract(payload,'$.cleared_at') IS NULL
        AND coalesce(json_extract(payload,'$.search_id'),'default')=?
        ORDER BY created_at DESC, id DESC LIMIT 1""", (scope, search_id)).fetchone()

    if row:
        return {**dict(row), 'target_count': row['target_count'] or pool_target(db, scope, search_id),
                'pool_count': progress_count(active_ids(db, scope, search_id), row['status'])}


def refill(store, scope, *, search_id=DEFAULT_SEARCH, scheduled_at=None, lost=False):
    pool = store.get(scope, 'settings', setting_key('finder_pool', search_id))
    if not pool:
        return
    with store.db() as db:
        count = len(active_ids(db, scope, search_id))
        low = count < pool_target(db, scope, search_id) and (lost or count < len(pool['ids']))
        latest = latest_run(db, scope, search_id)
    if not latest or latest['status'] in ('queued', 'running'):
        return
    if not low and scheduled_at is None and pool['run_id'] is not None:
        return
    try:
        return enqueue(store, scope, search_id=search_id, scheduled_at=scheduled_at, replace_missing=low)
    except ValueError:
        # Offline, paused, or missing a profile. Keep the decision and retry on the next check.
        return


def maintain_pools(store, *, at=None):
    instant = at or datetime.now(timezone.utc)
    with store.db() as db:
        interviewed = {row[0] for row in db.execute("""SELECT scope FROM records
            WHERE kind='settings' AND id='finder_profile'""")}
        pools = db.execute("""SELECT scope,id FROM records
            WHERE kind='settings' AND (id='finder_pool' OR id GLOB 'finder_pool:*')""").fetchall()
    for scope in sorted(interviewed):
        try:
            enqueue(store, scope, scheduled_at=instant)
        except ValueError:
            continue
    for scope, key in pools:
        search_id = key.partition(':')[2] or DEFAULT_SEARCH
        if search_id != DEFAULT_SEARCH or scope not in interviewed:
            refill(store, scope, search_id=search_id, scheduled_at=instant)


def execute_finder(store, run):
    payload, scope, run_id = run['payload'], run['scope'], run['id']
    provider = provider_settings()['CAREER_MODEL_PROVIDER']
    try:
        if payload.get('dry_run'):  # A demo left queued by an older UI must never become a paid run.
            store.finish(scope, run_id, 'interrupted', {'summary': 'Legacy demo closed.'})
            return
        if payload.get('retry_provider') and payload['retry_provider'] != provider:
            raise ValueError('Provider changed. Start a new search.')
        _, summary = run_live(store, scope, run_id, Criteria.model_validate(upgrade_saved_routes(payload['criteria'])))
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

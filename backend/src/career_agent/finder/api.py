"""Local Finder settings, queue controls and a cursor over displayable Finder events."""
import json
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field, StrictBool

from ..models import StrictModel
from .backlog import Backlog, skip_label
from .criteria import Criteria, record, rejection
from .levels import posting_level
from .dossier import dossier
from .outcome import feed_warning, finished_outcome
from .profile import NO_PROFILE, profile_summary
from .options import ROUTES, Selections, migrate, options
from .pool import active_ids, pace, progress_count
from .queue import refill, engine_criteria, enqueue, latest_run, saved_settings, stored_settings
from .labels import batch_view, default_csv, load_batch, record_label
from .ranking import preferences_view, toggle_signal
from .runtime import live_status
from .sources import MyGreenhouse



class SignalSwitch(StrictModel):
    enabled: StrictBool


class StartRun(StrictModel):
    criteria: Criteria | Selections | None = None


class Label(StrictModel):
    feedback: Literal['yes', 'no']
    note: str | None = Field(default=None, max_length=2000)


class EvalLabel(StrictModel):
    label: Literal['yes', 'no']
    reason: str | None = Field(default='', max_length=2000)


def run_view(store, scope, row):
    message = {'interrupted': 'The worker stopped before the run finished', 'running': 'Searching'}.get(
        row['status'], row['summary'])
    outcome = preview = None
    with store.db() as db:
        pool = active_ids(db, scope)
        target = row.get('pool_target') or 2 * pace(db, scope)
    if row['status'] not in ('queued', 'running'):
        with store.db() as db:
            ids = json.dumps(list(pool)) if pool is not None else None
            saved = db.execute("""SELECT posting FROM finder_jobs WHERE scope=? AND run_id=? AND status!='skipped'
                                  AND (? IS NULL OR id IN (SELECT value FROM json_each(?)))
                                  ORDER BY id DESC LIMIT 1""", (scope, row['id'], ids, ids)).fetchone()
            if saved:
                job = json.loads(saved['posting'])
                if not rejection(record(job), engine_criteria(saved_settings(store, scope)), datetime.now(timezone.utc).date()):
                    preview = dict(title=job['title'], company=job['company'], posting_level=asdict(posting_level(job)))
            event = db.execute('''SELECT payload FROM events WHERE scope=? AND run_id=?
                AND kind='finder_summary' ORDER BY id DESC LIMIT 1''', (scope, row['id'])).fetchone()
            if event:
                summary = json.loads(event['payload'])
                outcome = summary.get('outcome')
                if (outcome is None or 'reason_counts' not in outcome) and summary.get('overall'):
                    outcome = finished_outcome(db, scope, row['id'], summary['overall'], historical=True)
                    # Replace the old worker's generic feed warning on already-finished runs.
                    message = message.replace('Some employer feeds could not be read. Available matches were kept.', '').strip()
                    if not outcome['saved']:
                        message = message.replace(' Available matches were kept.', '')
        if outcome and (notice := feed_warning(outcome)) and notice not in message:
            message = notice if row['status'] == 'completed' else ' '.join(filter(None, (message, notice)))
    return {'id': row['id'], 'status': row['status'], 'message': message, 'outcome': outcome,
            'preview': preview, 'preparation': row.get('preparation'),
            'pool_count': progress_count(pool, row['status']), 'target_count': target,
            'target_roles': row['criteria']['target_roles'],
            'routes': row['criteria']['enabled_routes']}


def finder_router(store, scope):
    def reject_legacy_mode(request: Request):
        # Old clients must not mistake a demo job ID for a live job ID.
        if 'dry_run' in request.query_params:
            raise HTTPException(422, 'Finder UI endpoints accept live records only')

    router = APIRouter(prefix='/finder', dependencies=[Depends(reject_legacy_mode)])
    backlog = Backlog(store, scope)

    @router.get('/preferences')
    def preferences():
        return preferences_view(store, scope)

    @router.put('/preferences/signals/{job_id}')
    def update_signal(job_id: int, body: SignalSwitch):
        try:
            toggle_signal(store, scope, job_id, body.enabled)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        return preferences_view(store, scope)

    @router.get('/status')
    def configuration():
        status = live_status()
        budget = store.experiment_budget()
        if status['ready'] and budget and (budget['status'] == 'paused' or budget['remaining_usd'] <= 0):
            status.update(ready=False, message='Shared experiment allowance paused or exhausted')
        if not profile_summary(store, scope)['facts']:
            status.update(ready=False, message=NO_PROFILE)
        return status

    @router.get('/profile')
    def profile():
        return profile_summary(store, scope)

    def run_row(run_id):
        row = store.get_run(scope, run_id)
        if not row or row.get('agent') != 'finder' or row.get('dry_run'):
            raise HTTPException(404, 'Finder run not found')
        return row

    def validate_routes(criteria):
        unknown = set(criteria.enabled_routes) - ROUTES.keys() - {MyGreenhouse.route}
        if unknown:
            raise HTTPException(422, 'Unknown Finder routes: ' + ', '.join(sorted(unknown)))

    @router.get('/options')
    def selection_options():
        return options()

    @router.get('/criteria')
    def criteria(view: Literal['engine', 'selections'] = 'engine'):
        saved = saved_settings(store, scope)
        if view == 'selections':
            if isinstance(saved, Criteria):
                return migrate(saved)
            return saved.model_copy(update={'rule_profile': engine_criteria(saved).profile})
        return engine_criteria(saved)

    @router.put('/criteria')
    def save(body: Criteria | Selections):
        engine = engine_criteria(body)
        validate_routes(engine)
        settings = engine if isinstance(body, Criteria) else body
        store.put(scope, 'settings', 'finder_criteria', stored_settings(settings))
        return settings

    @router.post('/runs', status_code=202)
    def start(body: StartRun = StartRun()):
        try:
            if body.criteria is not None:
                validate_routes(engine_criteria(body.criteria))
            run_id = enqueue(store, scope, body.criteria)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return run_view(store, scope, run_row(run_id))

    @router.get('/runs/latest')
    def latest():
        with store.db() as db:
            row = latest_run(db, scope)
        return run_view(store, scope, run_row(row['id'])) if row else None

    @router.get('/runs/{run_id}')
    def status(run_id: str):
        return run_view(store, scope, run_row(run_id))

    @router.get('/runs/{run_id}/events')
    def events(run_id: str, after: int = Query(default=0, ge=0)):
        row = run_row(run_id)
        # Filter in SQL so provider prompts and private profile inputs never enter this response.
        with store.db() as db:
            batch = db.execute("""SELECT id, kind, payload FROM events WHERE scope=? AND run_id=?
                                  AND id>? AND kind GLOB 'finder_*' ORDER BY id LIMIT 201""",
                               (scope, run_id, after)).fetchall()
        items = []
        for event in batch[:200]:
            data = json.loads(event['payload'])
            keys = ('rule_reasons', 'route', 'title_variant', 'progress', 'reason', 'error_type', 'titles', 'fallback',
                    'cost_usd', 'routes', 'overall', 'disabled_routes', 'stop_reason', 'company',
                    'location', 'job_title', 'posting_level', 'job_id', 'position', 'scanned', 'title_matches', 'board', 'board_token', 'http_status', 'truncated', 'posting_flag')
            item = {'id': event['id'], 'kind': event['kind'].removeprefix('finder_'),
                    **{k: data[k] for k in keys if k in data}}
            if item['kind'] == 'dedupe_skip':
                item['reason'] = skip_label(data.get('reason'))
            if item['kind'] == 'judge':
                item['overall_score'] = data.get('overall_score')
            if item['kind'] == 'rank':
                item['ranked_count'] = len(data['ranked'])
            items.append(item)
        return {'run': run_view(store, scope, row), 'events': items, 'has_more': len(batch) > 200}

    @router.get('/backlog')
    def jobs():
        criteria, today = engine_criteria(saved_settings(store, scope)), datetime.now(timezone.utc).date()
        rows, _ = backlog.rank(criteria, today, trim=False)
        fields = ('id', 'rule_reasons', 'company_history_tags', 'posting_level', 'company', 'company_token', 'title', 'location', 'url', 'posted_at', 'route', 'overall', 'band',
                  'rank_score', 'rank_reason', 'scores', 'strengths', 'gaps', 'eligibility_unverified', 'status', 'feedback', 'criteria_checks', 'mismatch_flag', 'summary',
                  'employment_type', 'salary', 'remote_status', 'posting_flag', 'ats', 'employer_url')
        resolved_new = False
        for row in rows:
            if not row.get('ats'):
                resolved = backlog.resolve(row['id'])
                resolved_new |= bool(resolved.get('employer_url'))
        if resolved_new:
            rows, _ = backlog.rank(criteria, today, trim=False)
        return [{**{k: r.get(k) for k in fields}, **dossier(r, r['strengths'], r['gaps'], r.get('description'))} for r in rows]

    @router.post('/jobs/{job_id}/feedback')
    def feedback(job_id: int, body: Label):
        status = 'saved' if body.feedback == 'yes' else 'skipped'
        try:
            if body.feedback == 'yes':
                from ..apply_deck import save_finder_job
                save_finder_job(backlog, job_id, body.note)
            else:
                backlog.mark(job_id, body.feedback, body.note, status, backlog_only=True)
                refill(store, scope)
        except ValueError as exc:
            raise HTTPException(404, 'Job is no longer in this Finder backlog') from exc
        return {'id': job_id, 'status': status, 'feedback': body.feedback}

    @router.get('/label-batch')
    def label_batch():
        """Jobs for the labeling deck. Finder scores are omitted. Swipes never queue an application."""
        if batch_view(store, scope)['total'] == 0 and default_csv(store.app_path.parent).is_file():
            load_batch(store, scope, default_csv(store.app_path.parent))
        return batch_view(store, scope)

    @router.post('/labels/{job_id}')
    def save_label(job_id: int, body: EvalLabel):
        try:
            saved = record_label(store, scope, job_id, body.label, body.reason or '')
        except ValueError as exc:
            raise HTTPException(404 if 'Unknown' in str(exc) else 422, str(exc)) from exc
        view = batch_view(store, scope)
        return {'id': job_id, 'label': saved['label'], 'reason': saved['reason'],
                'queued_application': False, 'labeled': view['labeled'], 'remaining': view['remaining']}

    return router

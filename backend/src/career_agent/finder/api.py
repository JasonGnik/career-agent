"""Local Finder settings, queue controls and a cursor over displayable Finder events."""
import json
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field, StrictBool, StringConstraints

from .. import employer_boards
from ..ats_schema import parse_posting
from ..job_identity import canonical_posting
from ..models import StrictModel
from ..posting_guard import clean_posting
from .backlog import Backlog, company_key, review_decision, skip_label
from .criteria import Criteria, checks_for, record, rejection
from .levels import posting_level
from .dossier import dossier
from .outcome import feed_warning, finished_outcome
from .preferences import eligibility, load_preferences
from .profile import NO_PROFILE, profile_summary, ranking_profile
from .options import ROUTES, Selections, migrate, options
from .pool import active_ids, pool_target, progress_count
from .queue import refill, engine_criteria, enqueue, latest_run, saved_settings, stored_settings
from .labels import batch_view, default_csv, load_batch, record_label
from .ranking import preferences_view, toggle_signal
from .runtime import live_status
from .searches import DEFAULT_SEARCH, require_search, save_search, searches, setting_key
from .sources import MyGreenhouse



class SignalSwitch(StrictModel):
    enabled: StrictBool


class StartRun(StrictModel):
    criteria: Criteria | Selections | None = None


class JobLink(StrictModel):
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2048)]


class SearchName(StrictModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class Label(StrictModel):
    feedback: Literal['yes', 'no']
    note: str | None = Field(default=None, max_length=2000)


class EvalLabel(StrictModel):
    label: Literal['yes', 'no']
    reason: str | None = Field(default='', max_length=2000)


def selection_view(settings: Selections):
    return {**settings.model_dump(), 'rule_profile': engine_criteria(settings).profile,
            'search_titles': settings.search_titles}

def run_view(store, scope, row):
    search_id = row.get('search_id', DEFAULT_SEARCH)
    message = {'interrupted': 'The worker stopped before the run finished', 'running': 'Searching'}.get(
        row['status'], row['summary'])
    outcome = preview = None
    with store.db() as db:
        pool = active_ids(db, scope, search_id)
        target = row.get('pool_target') or pool_target(db, scope, search_id)
    if row['status'] not in ('queued', 'running'):
        with store.db() as db:
            ids = json.dumps(list(pool)) if pool is not None else None
            saved = db.execute("""SELECT posting FROM finder_jobs WHERE scope=? AND run_id=? AND status!='skipped'
                                  AND (? IS NULL OR id IN (SELECT value FROM json_each(?)))
                                  ORDER BY id DESC LIMIT 1""", (scope, row['id'], ids, ids)).fetchone()
            if saved:
                job = json.loads(saved['posting'])
                criteria = engine_criteria(saved_settings(store, scope, search_id))
                if not rejection(record(job), criteria, datetime.now(timezone.utc).date()):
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
    selections = None
    if row['status'] in ('queued', 'running') and row.get('selections'):
        selections = selection_view(Selections.model_validate(row['selections']))
    return {'id': row['id'], 'selections': selections, 'search_id': search_id, 'status': row['status'], 'message': message, 'outcome': outcome,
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
    Backlog(store, scope)

    def selected_search(search_id: str = DEFAULT_SEARCH):
        return require_search(store, scope, search_id)

    SearchId = Annotated[str, Depends(selected_search)]

    @router.get('/searches')
    def list_searches():
        return searches(store, scope)

    @router.post('/searches', status_code=201)
    def create_search(body: SearchName):
        return save_search(store, scope, body.name)

    @router.patch('/searches/{search_id}')
    def rename_search(search_id: str, body: SearchName):
        return save_search(store, scope, body.name, search_id)

    @router.get('/preferences')
    def preferences(search_id: SearchId):
        return preferences_view(store, scope, search_id)

    @router.put('/preferences/signals/{job_id}')
    def update_signal(job_id: int, body: SignalSwitch, search_id: SearchId):
        try:
            toggle_signal(store, scope, job_id, body.enabled, search_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        return preferences_view(store, scope, search_id)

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
    def criteria(search_id: SearchId, view: Literal['engine', 'selections'] = 'engine'):
        saved = saved_settings(store, scope, search_id)
        if view == 'selections':
            return selection_view(migrate(saved) if isinstance(saved, Criteria) else saved)
        return engine_criteria(saved)

    @router.put('/criteria')
    def save(body: Selections | Criteria, search_id: SearchId):
        engine = engine_criteria(body)
        validate_routes(engine)
        settings = engine if isinstance(body, Criteria) else body
        store.put(scope, 'settings', setting_key('finder_criteria', search_id), stored_settings(settings))
        return selection_view(settings) if isinstance(settings, Selections) else settings

    @router.post('/runs', status_code=202)
    def start(search_id: SearchId, body: StartRun = StartRun()):
        try:
            if body.criteria is not None:
                validate_routes(engine_criteria(body.criteria))
            run_id = enqueue(store, scope, body.criteria, search_id=search_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return run_view(store, scope, run_row(run_id))

    @router.get('/runs/latest')
    def latest(search_id: SearchId):
        with store.db() as db:
            row = latest_run(db, scope, search_id)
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

    @router.delete('/backlog')
    def clear(search_id: SearchId, confirmed_count: int = Query(gt=0)):
        from ..apply_deck import clear_found_jobs
        try:
            return {'cleared': clear_found_jobs(store, scope, search_id, confirmed_count)}
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post('/jobs', status_code=201)
    def add_job(body: JobLink, search_id: SearchId):
        posting = parse_posting(body.url)
        if not posting or not employer_boards.SLUG.fullmatch(posting.board):
            raise HTTPException(422, 'Use a Greenhouse, Lever or Ashby job link.')
        if not live_status()['live_enabled']:
            raise HTTPException(409, 'Live employer lookups are disabled.')
        key = canonical_posting(posting.apply_url)
        rows, errors = employer_boards.read_board(posting.ats, posting.board, eu='.eu.' in posting.host)
        if errors:
            raise HTTPException(503, 'Could not check this employer’s board. Try again later.')
        row = next((row for row in rows if canonical_posting(row['url']) == key), None)
        if not row or not row.get('title') or not row.get('company'):
            raise HTTPException(404, 'This job is no longer listed on the employer’s board.')
        description, flagged = clean_posting(row.get('description') or '')
        job = record({**row, 'url': posting.apply_url, 'route': 'job_link', 'board': posting.board,
                      'company_token': posting.board, 'posted_at': row.get('source_posted_at'),
                      'description': description, 'posting_flag': flagged or bool(row.get('posting_flag')),
                      'detail_verified': True})
        criteria = engine_criteria(saved_settings(store, scope, search_id))
        profile = ranking_profile(criteria.profile, profile_summary(store, scope)['facts'])
        decision, excluded = review_decision(asdict(job), criteria, datetime.now(timezone.utc).date(), profile)
        reason, unverified = eligibility(job, load_preferences(store, scope), criteria.rule_profile)
        if excluded or reason:
            raise HTTPException(409, reason or 'This job falls outside your search filters.')
        backlog = Backlog(store, scope, search_id)
        job_id = backlog.save('job_link', job, key, company_key(job.company), checks_for(decision),
                              eligibility_unverified=unverified, employer={'employer_url': job.url, 'ats': posting.ats})
        if not job_id:
            raise HTTPException(409, 'You already added, skipped or applied to this job.')
        return {'id': job_id}

    @router.get('/backlog')
    def jobs(search_id: SearchId):
        backlog = Backlog(store, scope, search_id)
        criteria = engine_criteria(saved_settings(store, scope, search_id))
        today = datetime.now(timezone.utc).date()
        rows, _ = backlog.rank(criteria, today, trim=False, annotate_saved=True)
        fields = ('id', 'rule_reasons', 'company_history_tags', 'posting_level', 'company', 'company_token', 'title', 'location', 'url', 'posted_at', 'route', 'score', 'overall', 'band',
                  'rank_score', 'rank_reason', 'scores', 'strengths', 'gaps', 'eligibility_unverified', 'status', 'feedback', 'criteria_checks', 'mismatch_flag', 'summary',
                  'employment_type', 'salary', 'remote_status', 'posting_flag', 'ats', 'employer_url', 'saved_in_other_searches')
        resolved_new = False
        for row in rows:
            if not row.get('ats'):
                resolved = backlog.resolve(row['id'])
                resolved_new |= bool(resolved.get('employer_url'))
        if resolved_new:
            rows, _ = backlog.rank(criteria, today, trim=False, annotate_saved=True)
        return [{**{k: r.get(k) for k in fields}, **dossier(r, r['strengths'], r['gaps'], r.get('description'))} for r in rows]

    @router.post('/jobs/{job_id}/feedback')
    def feedback(job_id: int, body: Label, search_id: SearchId):
        backlog = Backlog(store, scope, search_id)
        status = 'saved' if body.feedback == 'yes' else 'skipped'
        try:
            if body.feedback == 'yes':
                from ..apply_deck import save_finder_job
                save_finder_job(backlog, job_id, body.note)
            else:
                backlog.mark(job_id, body.feedback, body.note, status, backlog_only=True)
                refill(store, scope, search_id=search_id)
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

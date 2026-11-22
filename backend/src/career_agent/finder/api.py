"""Local Finder settings, queue controls and a cursor over displayable Finder events."""
import json
from datetime import datetime, timezone
from functools import lru_cache
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import Field

from ..models import StrictModel
from .backlog import Backlog
from .criteria import Criteria
from .queue import enqueue, saved_criteria
from .runtime import DEMO_SCOPE, demo_store
from .sources import DOMAINS, MyGreenhouse


class StartRun(StrictModel):
    dry_run: bool = Field(default=True, strict=True)


class Label(StrictModel):
    feedback: Literal['yes', 'no']
    note: str | None = Field(default=None, max_length=2000)


def run_view(row):
    message = {'interrupted': 'The worker stopped before the run finished', 'running': 'Searching'}.get(
        row['status'], row['summary'])
    return {'id': row['id'], 'status': row['status'], 'dry_run': row['dry_run'], 'message': message,
            'target_count': row['criteria']['target_count'], 'target_roles': row['criteria']['target_roles'],
            'routes': row['criteria']['enabled_routes']}


def finder_router(store, scope):
    router = APIRouter(prefix='/finder')

    @lru_cache(maxsize=2)
    def backlog(dry):
        return Backlog(demo_store(store.app_path.parent), DEMO_SCOPE) if dry else Backlog(store, scope)

    def run_row(run_id):
        row = store.get_run(scope, run_id)
        if not row or row.get('agent') != 'finder':
            raise HTTPException(404, 'Finder run not found')
        return row

    @router.get('/criteria')
    def criteria():
        return saved_criteria(store, scope)

    @router.put('/criteria')
    def save(body: Criteria):
        unknown = set(body.enabled_routes) - DOMAINS.keys() - {MyGreenhouse.route}
        if unknown:
            raise HTTPException(422, 'Unknown Finder routes: ' + ', '.join(sorted(unknown)))
        store.put(scope, 'settings', 'finder_criteria', {'criteria': body.model_dump()})
        return body

    @router.post('/runs', status_code=202)
    def start(body: StartRun):
        try:
            run_id = enqueue(store, scope, body.dry_run)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return run_view(run_row(run_id))

    @router.get('/runs/latest')
    def latest(dry_run: bool):
        with store.db() as db:
            row = db.execute("""SELECT id FROM runs WHERE scope=? AND json_extract(payload,'$.agent')='finder'
                AND json_extract(payload,'$.dry_run')=? ORDER BY created_at DESC, id DESC LIMIT 1""",
                             (scope, dry_run)).fetchone()
        return run_view(run_row(row['id'])) if row else None

    @router.get('/runs/{run_id}')
    def status(run_id: str):
        return run_view(run_row(run_id))

    @router.get('/runs/{run_id}/events')
    def events(run_id: str, after: int = Query(default=0, ge=0)):
        row = run_row(run_id)
        workspace = backlog(row['dry_run'])
        # Filter in SQL so provider prompts and private profile inputs never enter this response.
        with workspace.store.db() as db:
            batch = db.execute("""SELECT id, kind, payload FROM events WHERE scope=? AND run_id=?
                                  AND id>? AND kind GLOB 'finder_*' ORDER BY id LIMIT 201""",
                               (workspace.scope, run_id, after)).fetchall()
        items = []
        for event in batch[:200]:
            data = json.loads(event['payload'])
            keys = ('route', 'title_variant', 'progress', 'reason', 'error_type', 'titles', 'fallback',
                    'cost_usd', 'routes', 'overall', 'disabled_routes', 'stop_reason', 'company',
                    'job_title', 'job_id', 'position')
            item = {'id': event['id'], 'kind': event['kind'].removeprefix('finder_'),
                    **{k: data[k] for k in keys if k in data}}
            if item['kind'] == 'judge' and data.get('judgment'):
                item.update(tier=data['judgment']['tier'], score=data['judgment']['score'])
            if item['kind'] == 'rank':
                item['ranked_count'] = len(data['ranked'])
            items.append(item)
        return {'run': run_view(row), 'events': items, 'has_more': len(batch) > 200}

    @router.get('/backlog')
    def jobs(dry_run: bool):
        rows, _ = backlog(dry_run).rank(saved_criteria(store, scope), datetime.now(timezone.utc).date(), trim=False)
        fields = ('id', 'company', 'title', 'location', 'url', 'posted_at', 'route', 'tier', 'score',
                  'rank_score', 'reason', 'status', 'feedback')
        return [{k: r[k] for k in fields} for r in rows]

    @router.post('/jobs/{job_id}/feedback')
    def feedback(job_id: int, dry_run: bool, body: Label):
        status = 'saved' if body.feedback == 'yes' else 'skipped'
        try:
            backlog(dry_run).mark(job_id, body.feedback, body.note, status, backlog_only=True)
        except ValueError as exc:
            raise HTTPException(404, 'Job is no longer in this Finder backlog') from exc
        return {'id': job_id, 'status': status, 'feedback': body.feedback}

    return router

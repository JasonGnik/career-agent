"""Scoped model usage and daily admission against the existing charge ledger."""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import json
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field


def midnight(day):
    return datetime.combine(day, time.min).astimezone(timezone.utc).isoformat()


def daily_budget(db, scope, stamp):
    today = datetime.fromisoformat(stamp).astimezone().date()
    setting = db.execute("SELECT json_extract(payload,'$.cap_usd') FROM records WHERE scope=? AND kind='daily_budget' AND id='current'",
                         (scope,)).fetchone()
    cap = setting[0] if setting else None
    settled = held = Decimal(0)
    for actual, reserved in db.execute("""SELECT actual,reserved FROM charges
            WHERE scope=? AND created_at>=? AND created_at<?""",
            (scope, midnight(today), midnight(today + timedelta(days=1)))):
        if actual is None:
            held += Decimal(str(reserved))
        else:
            settled += Decimal(str(actual))
    return dict(today=today, cap_usd=cap, settled_usd=float(settled), held_usd=float(held),
                paused=cap is not None and settled + held >= Decimal(str(cap)))


def check_daily_budget(db, scope, stamp, amount=0):
    budget = daily_budget(db, scope, stamp)
    if budget['cap_usd'] is None:
        return
    committed = Decimal(str(budget['settled_usd'])) + Decimal(str(budget['held_usd']))
    if budget['paused'] or committed + Decimal(str(amount)) > Decimal(str(budget['cap_usd'])):
        raise ValueError('Daily spending cap reached or insufficient for this request')


def stage_name(meta, run):
    stage = meta.get('stage') or run.get('stage') or ''
    step = meta.get('application_stage') or meta.get('tool') or ''
    if stage in ('card_extract', 'fit_extraction', 'fit_extract'):
        return 'Fit extraction'
    if stage.startswith(('finder_', 'web_search', 'search')) or run.get('agent') == 'finder':
        return 'Search'
    if stage in ('application_navigation', 'application_answer_judgment', 'form_fill', 'fill') or step == 'fill_answers':
        return 'Form fill'
    if (stage in ('essays', 'essay', 'application_writing') or run.get('result_type') == 'answer_draft'
            or step.startswith('cover/') or 'apply_answers' in step):
        return 'Essays'
    return (step or stage or 'Unknown').replace('_', ' ').capitalize()


def calls(db, scope, start, stop):
    charges = db.execute("""SELECT id,run_id,actual FROM charges
                            WHERE scope=? AND created_at>=? AND created_at<?""", (scope, start, stop))
    paid = {cid: (rid, actual, {}) for cid, rid, actual in charges}
    subscriptions = {}
    answers = {}
    context = {}
    events = db.execute("""SELECT e.id,e.run_id,e.kind,e.payload,e.created_at
        FROM events e WHERE scope=? AND kind IN ('request_started','usage','model_request','answer_usage','cost_context')
        AND (kind!='model_request' OR json_extract(payload,'$.provider') IN ('codex','claude'))
        AND run_id IN (
            SELECT run_id FROM events WHERE scope=? AND kind IN ('model_request','usage')
                AND created_at>=? AND created_at<?
            UNION
            SELECT run_id FROM charges WHERE scope=? AND created_at>=? AND created_at<?)
        ORDER BY e.id""", (scope, scope, start, stop, scope, start, stop))
    for eid, rid, kind, payload, stamp in events:
        meta = json.loads(payload)
        cid = meta.get('charge_id')
        if kind == 'cost_context':
            context[rid] = meta
        elif kind == 'answer_usage':
            pending = answers.get(rid, set())
            if not cid and len(pending) == 1:
                cid = next(iter(pending))
            if cid in paid and paid[cid][0] == rid:
                pending.discard(cid)
                paid[cid][2].update(meta['usage'], provider=meta['provider'], model=meta.get('model'))
        elif cid:
            if cid in paid and paid[cid][0] == rid:
                target = paid[cid][2]
                target.update(meta)
                if meta.get('tool') == 'fill_answers':
                    answers.setdefault(rid, set()).add(cid)
        elif meta.get('provider') in ('codex', 'claude') and kind in ('model_request', 'usage'):
            key = rid, meta.get('call_id') or eid
            subscriptions.setdefault(key, (stamp, {}))[1].update(meta)
        elif kind == 'usage' and start <= stamp < stop:
            yield rid, 'unknown', None, meta
    for rid, actual, meta in paid.values():
        yield rid, 'api', actual, {**context.get(rid, {}), **meta}
    for (rid, _), (stamp, meta) in subscriptions.items():
        if start <= stamp < stop:
            yield rid, 'subscription', None, meta


def report(db, scope, first, last):
    start, stop = midnight(first), midnight(last + timedelta(days=1))
    submitted = db.execute("""SELECT count(*) FROM records WHERE scope=? AND kind='application'
        AND json_extract(payload,'$.submitted_at')>=? AND json_extract(payload,'$.submitted_at')<?""",
        (scope, start, stop)).fetchone()[0]
    rows = []
    runs = {}
    applications = {}
    for rid, billing, actual, meta in calls(db, scope, start, stop):
        if rid not in runs:
            row = db.execute('SELECT payload FROM runs WHERE scope=? AND id=?', (scope, rid)).fetchone()
            runs[rid] = json.loads(row[0]) if row else {}
        run = runs[rid]
        job = run.get('job') or {}
        key = (f"finder-{run['finder_id']}" if run.get('finder_id') else
               meta.get('application_job_id') or run.get('application_id') or job.get('id'))
        application = None
        ats = meta.get('ats') or job.get('ats')
        if key and key not in applications:
            applications[key] = db.execute("""SELECT json_extract(payload,'$.job.company'),json_extract(payload,'$.job.title'),
                coalesce(json_extract(payload,'$.ats'),json_extract(payload,'$.job.ats'))
                FROM records WHERE scope=? AND kind IN ('application','apply_card') AND id=? ORDER BY kind LIMIT 1""",
                (scope, key)).fetchone()
        if key:
            company, title, platform = applications[key] or (job.get('company'), job.get('title'), None)
            ats = platform or ats
            application = ' · '.join(filter(None, [company, title, str(key)]))
        tokens = meta.get('input_tokens')
        if tokens is not None:
            tokens += (meta.get('cache_creation_input_tokens') or 0) + (meta.get('cache_read_input_tokens') or 0)
        rows.append(dict(application=application, ats=ats, stage=stage_name(meta, run),
                         provider=meta.get('provider') or 'Unknown', model=meta.get('model') or 'Unknown',
                         calls=1, input_tokens=tokens, output_tokens=meta.get('output_tokens'),
                         cached_input_tokens=meta.get('cached_input_tokens', meta.get('cache_read_input_tokens')),
                         reasoning_output_tokens=meta.get('reasoning_output_tokens'),
                         reasoning_effort=meta.get('reasoning_effort'),
                         settled_usd=actual, billing=billing, pending=int(billing == 'api' and actual is None)))
    return dict(start=first, end=last, submitted=submitted, rows=rows)


class DailyCap(BaseModel):
    cap_usd: float | None = Field(strict=True, ge=0, allow_inf_nan=False)


def costs_router(store, scope):
    from .store import now
    router = APIRouter(prefix='/costs')

    @router.get('')
    def costs(period: Literal['day', 'week'] = 'day', date: date | None = Query(None, ge=date(2, 1, 1), le=date(9998, 12, 31))):
        first = date or datetime.now().date()
        if period == 'week':
            first -= timedelta(days=first.weekday())
        last = first + timedelta(days=6 if period == 'week' else 0)
        with store.db() as db:
            db.execute('BEGIN')
            return report(db, scope, first, last)

    @router.get('/budget')
    def read():
        with store.db() as db:
            return daily_budget(db, scope, now())

    @router.put('/budget')
    def update(body: DailyCap):
        store.put(scope, 'daily_budget', 'current', body.model_dump())
        return read()

    return router

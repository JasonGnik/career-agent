"""Retry Finder or a requested answer draft after an explicit provider refusal."""
import json
from datetime import datetime, timedelta, timezone
from functools import cache

from .config import settings
from .providers import ProviderLimit
from .store import ident, now, run_cleared


def retry(store, scope, run_id, payload, error, provider):
    attempts = payload.get('limit_attempts', 0)
    seconds = max(1, error.retry_after or min(900, 5 * 2 ** min(attempts, 8)))
    retry_at = (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()
    updates = dict(retry_at=retry_at, limit_attempts=attempts + 1,
                   retry_provider=provider,
                   summary='Provider limit reached. Retrying at ' + retry_at)
    if run_id:
        store.finish(scope, run_id, 'queued', updates)
    else:
        run_id = ident()
        with store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if run_cleared(db, scope, payload['draft_run_id']):
                return
            db.execute('INSERT INTO runs VALUES (?,?,?,?,?)',
                       (run_id, scope, 'queued', json.dumps({**payload, **updates}), now()))
    store.event(scope, run_id, 'provider_limit', dict(retry_at=retry_at, delay_seconds=seconds))
    return retry_at


def pending_draft(db, scope, job_id, provider):
    return db.execute("""SELECT json_extract(payload,'$.retry_at') FROM runs
        WHERE scope=? AND status IN ('queued','running') AND json_extract(payload,'$.agent')='draft_answers'
        AND json_extract(payload,'$.finder_id')=? AND json_extract(payload,'$.retry_provider')=?""",
        (scope, job_id, provider)).fetchone()


def request_after_prep(store, scope, card, *, priority=True):
    from .apply_deck import _find_card, can_draft
    if (card.get('offline') or not can_draft()
            or card['status'] not in ('preparing', 'ready', 'needs_you', 'awaiting_answer', 'needs_manual')):
        return
    provider = settings()['CAREER_MODEL_PROVIDER']
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        if not _find_card(db, scope, card['finder_id']):
            return
        if not pending_draft(db, scope, card['finder_id'], provider):
            payload = dict(agent='draft_answers', finder_id=card['finder_id'], priority=priority,
                           draft_run_id=ident(), retry_provider=provider, depends_on=card.get('prep_run_id'))
            db.execute('INSERT INTO runs VALUES (?,?,?,?,?)', (ident(), scope, 'queued', json.dumps(payload), now()))


def queue_existing_drafts(store):
    from .apply_deck import (KIND, answer_fact_inputs, can_draft, can_write_drafts, draft_questions,
                             draftable_card, prepared_review_form, review_profile)
    from .deck_answers import answer_memory

    if not can_draft():
        return
    provider = settings()['CAREER_MODEL_PROVIDER']

    @cache
    def candidate(scope):
        return review_profile(store, scope)

    @cache
    def memories(scope):
        return answer_memory(store, scope)

    with store.db() as db:
        rows = db.execute("""SELECT scope,payload FROM records WHERE kind=? AND
            json_array_length(payload,'$.form.fields')>0""", (KIND,)).fetchall()
        candidates = []
        for scope, payload in rows:
            card = json.loads(payload)
            if (draftable_card(card) and can_write_drafts(db, scope, card)
                    and not pending_draft(db, scope, card['finder_id'], provider)):
                candidates.append((scope, card))
    for scope, card in candidates:
        profile = candidate(scope)
        form = prepared_review_form(card, card['job'], lambda: profile, lambda: memories(scope))
        if draft_questions(form, card, profile) or answer_fact_inputs(form, card, profile)[2]:
            request_after_prep(store, scope, card, priority=False)


def draft(store, scope, job_id, run=None):
    from .apply_deck import draft_card_answers
    run_id = run['id'] if run else None
    provider = settings()['CAREER_MODEL_PROVIDER']
    if not run:
        with store.db() as db:
            pending = pending_draft(db, scope, job_id, provider)
        if pending:
            return dict(status='queued', retry_at=pending[0])
    payload = run['payload'] if run else dict(agent='draft_answers', finder_id=job_id, priority=True, draft_run_id=ident())
    if run and payload['retry_provider'] != provider:
        store.remove(scope, 'draft_retry', payload['draft_run_id'])
        store.finish(scope, run_id, 'interrupted', {'summary': 'Provider changed. Request a new draft.'})
        return
    try:
        draft_card_answers(store, scope, job_id, run_id=payload['draft_run_id'])
    except ProviderLimit as exc:
        return dict(status='queued', retry_at=retry(store, scope, run_id, payload, exc, provider))
    if run_id:
        store.remove(scope, 'draft_retry', payload['draft_run_id'])
        store.finish(scope, run_id, 'completed', {'summary': 'Draft request finished'})
    return dict(status='complete')

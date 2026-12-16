"""Revalidate open cards against public ATS endpoints without starting a browser."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import httpx

from .apply_deck import (_card, cache_prepared_review, can_write_drafts, form_changes, normalize_prepared_card,
                         reconcile_form, search_cards, transition)
from .ats_forms import PostingClosed, normalize_form, posting_payload
from .ats_schema import parse_deck_posting
from .finder.searches import DEFAULT_SEARCH


def public_payload(client, posting):
    if posting.ats == 'workday':
        response = client.get(posting.source_url)
        if response.status_code in (404, 410):
            raise PostingClosed()
        info = response.raise_for_status().json()['jobPostingInfo']
        if info.get('canApply') is False or info.get('isExpired') is True:
            raise PostingClosed()
        if not info.get('title'):
            raise ValueError('Incomplete Workday response')
        return info
    return posting_payload(posting, client)


def posting_live(client, url):
    posting = parse_deck_posting(url)
    if not posting:
        return False
    payload = public_payload(client, posting)
    if posting.ats == 'workday':
        return payload.get('canApply') is True or payload.get('isExpired') is False
    return str(payload['id']) == posting.job_id and bool(payload.get('title') or payload.get('text'))


def public_form(client, posting, reviewed):
    payload = public_payload(client, posting)
    if posting.ats == 'workday':
        return None
    if posting.ats == 'lever':
        # Lever only publishes controls on the hosted form, checked again on Yes.
        return None
    fresh = normalize_form(posting, payload)
    if posting.ats == 'greenhouse':
        # Keep hosted-only controls until the browser's full schema check.
        fresh.risk_flags = reviewed.risk_flags
        fresh.greenhouse_embedded = reviewed.greenhouse_embedded
        public_fields = {field.id: field for field in fresh.fields}
        for field in reviewed.fields:
            if public := public_fields.get(field.id):
                public.description = public.description or field.description
                public.placeholder = public.placeholder or field.placeholder
            if field.section in ('Employer form', 'Education'):
                fresh.fields.append(field)
            elif field.id == 'location' and field.control_id == 'candidate-location':
                for location in fresh.fields:
                    if location.id == field.id:
                        location.control_id = field.control_id
                        location.required |= field.required
    return fresh


def check_card(client, card):
    try:
        form = normalize_prepared_card(card)
        posting = parse_deck_posting(card['job']['employer_url'])
        if (not posting or form.apply_url != posting.apply_url or form.job_id != posting.job_id
                or form.ats != posting.ats):
            return 'unavailable', {}
        fresh = public_form(client, posting, form)
        if fresh is None:
            return 'availability_only', {}
        result = reconcile_form(form, fresh, card['answers'])
    except PostingClosed:
        return 'closed', dict(status='closed', reason='The employer closed this posting.')
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
        return 'unavailable', {}
    if result is None:
        return 'changed', dict(status='needs_manual',
                               reason='The employer changed the form. Re-prepare the application to review it.')
    bound, answers, added_required = result
    if answers == card['answers']:
        return 'unchanged', {}
    changes = form_changes(bound, answers)
    changes['status'] = 'needs_you' if changes['missing'] else 'ready'
    if added_required:
        changes['reason'] = 'The employer added required questions. Review them before approving.'
        return 'needs_you', changes
    changes['reason'] = ''
    return 'refreshed', changes


def check_queue(store, scope, finder_id=None, *, search_id=DEFAULT_SEARCH, transport=None):
    with store.db() as db:
        cards = [card for card in search_cards(db, scope, search_id)
                 if (finder_id is None or card['finder_id'] == finder_id)
                 and card['status'] in ('ready', 'needs_you') and not card.get('accepted_at')
                 and can_write_drafts(db, scope, card)]

    results = []
    with httpx.Client(transport=transport, timeout=6, follow_redirects=False) as client, ThreadPoolExecutor(8) as pool:
        for card, (outcome, changes) in zip(cards, pool.map(lambda c: check_card(client, c), cards)):
            job_id = card['finder_id']
            if changes:
                with store.db() as db:
                    db.execute('BEGIN IMMEDIATE')
                    current = _card(db, scope, job_id)
                    if current['version'] != card['version'] or not can_write_drafts(db, scope, current):
                        outcome = 'skipped'
                    else:
                        transition(db, scope, current, **changes)
                if outcome in ('refreshed', 'needs_you'):
                    cache_prepared_review(store, scope, job_id)
            results.append(dict(finder_id=job_id, outcome=outcome))
    return dict(counts=Counter(row['outcome'] for row in results), results=results)

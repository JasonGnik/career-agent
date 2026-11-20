"""General public research sources, metered through the application's shared ledger.

No direct browser access. The normal queue has one worker. Cached public page
evidence is shared by company and recruiter research in the same candidate scope.
"""
import hashlib
import math
import re
import time
from datetime import datetime, timezone
from . import tavily_search
from .config import readiness, settings
from .discovery import public_url
from .providers import BudgetStop
from .store import ident, now

CREDIT = tavily_search.BASIC_CREDIT_USD


def source_id(url):
    return 'research:' + hashlib.sha256(url.encode()).hexdigest()[:24]


def source_evidence(page):
    """Bounded exact excerpts, never model-generated or accepted from a source page."""
    if page.get('read_status') != 'page_checked':
        return []
    text = page.get('content', '')
    pieces = list(re.finditer(r'\S[\s\S]*?(?=\n\s*\n|\Z)', text))
    excerpts, seen, used = [], set(), 0
    for index, match in enumerate(pieces):
        start, end = match.span()
        # A short profile heading is still evidence; retain its contiguous context.
        if end - start < 8 and index + 1 < len(pieces):
            end = pieces[index + 1].end()
        while start < end:
            stop = min(start + 600, end)
            if stop < end:
                boundary = text.rfind(' ', start + 8, stop)
                if boundary > start:
                    stop = boundary
            quote = text[start:stop].strip()
            start = stop
            if len(quote) < 8 or quote in seen:
                continue
            if len(excerpts) >= 40 or used + len(quote) > 8000:
                return excerpts
            evidence_id = 'e:' + hashlib.sha256((page['id'] + '\n' + quote).encode()).hexdigest()[:16]
            excerpts.append({'evidence_id': evidence_id, 'quote': quote})
            seen.add(quote)
            used += len(quote)
    return excerpts


def evidence_view(page):
    """Tool context uses selected exact excerpts; complete source stays in trace/cache."""
    evidence = source_evidence(page)
    return {**{k: page.get(k) for k in ('id', 'url', 'title', 'read_status', 'fetched_at', 'rejection_reason')},
            'evidence': evidence,
            'excerpted': sum(len(e['quote']) for e in evidence) < len(page.get('content', ''))}


def fresh(row, seconds):
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(row['fetched_at'])).total_seconds()
        return 0 <= age <= seconds
    except (TypeError, KeyError, ValueError):
        return False


def checked_source(row, text):
    # Strip unrelated LinkedIn recommendations without imposing job-page rules.
    text = re.split(r'(?im)^\s*#{1,6}\s+(?:People also viewed|Similar profiles|Similar jobs)\b', text)[0].strip()
    blocked = bool(re.search(r'(?i)captcha|verify (?:you are|you.re) human|security verification|access denied', text))
    readable = len(text) >= 100 and not blocked
    return {**row, 'content': text[:12000], 'read_status': 'page_checked' if readable else 'unreadable',
            'truncated': len(text) > 12000, 'fetched_at': now(),
            'rejection_reason': None if readable else 'Source unreadable or access challenge'}


def _paid(provider, store, scope, run_id, operation, reserved, request, call):
    config = settings()
    state = readiness(config)
    if not state['ready'] or not config.get('TAVILY_API_KEY'):
        raise BudgetStop('Research needs enabled Tavily configuration')
    try:
        charge = store.reserve(scope, run_id, reserved,
            min(state['total_cap'], getattr(provider, 'total_cap', state['total_cap'])),
            min(state['run_cap'], getattr(provider, 'run_cap', state['run_cap'])))
    except ValueError as exc:
        raise BudgetStop('Research spending cap reached; no request sent') from exc
    meta = {'call_id': ident(), 'charge_id': charge, 'provider': 'tavily',
            'stage': 'research_' + operation, 'parent_tool_call_id': getattr(provider, 'parent_tool_call_id', None)}
    started = time.monotonic()
    store.event(scope, run_id, 'search_request_started', {**meta, 'operation': operation, 'request': request, 'reserved_usd': reserved})
    try:
        response = call(config['TAVILY_API_KEY'])
        usage = response.get('usage') or {}
        fallback = 1 if operation == 'search' else math.ceil(len(response['results']) / 5)
        credits = usage.get('credits', fallback)
        if isinstance(credits, bool) or not isinstance(credits, (float, int)) or not math.isfinite(credits) or credits < 0:
            raise ValueError('Invalid research source usage')
    except Exception as exc:
        store.event(scope, run_id, 'search_request_error', {**meta, 'error_type': type(exc).__name__,
                    'cost_status': 'unknown; reservation retained', 'latency_ms': round((time.monotonic()-started)*1000)})
        store.pause_experiment_budget('Uncertain research source charge; review billing before further live testing')
        raise RuntimeError('Research source request failed; reservation retained, no automatic retry') from None
    cost = credits * CREDIT
    store.settle(scope, charge, cost)
    store.event(scope, run_id, 'search_usage', {**meta, 'credits': credits, 'credits_reported': 'credits' in usage,
        'search_requests': int(operation == 'search'), 'estimated_usd': cost,
        'latency_ms': round((time.monotonic()-started)*1000), 'pricing_basis': 'PAYG credit equivalent, including free credits'})
    if cost > reserved:
        raise BudgetStop('Unexpected research source usage; stopped for accounting review')
    return response


def search_sources(provider, query, store, scope, run_id):
    query = query.strip()
    key = hashlib.sha256(' '.join(query.casefold().split()).encode()).hexdigest()[:32]
    cached = store.get(scope, 'research_search', key)
    if cached and fresh(cached, 3600):
        store.event(scope, run_id, 'search_reused', {'query': query, 'source_ids': [r['id'] for r in cached['sources']], 'cache': 'shared research cache'})
        return cached['sources']
    # Empty domain filters intentionally avoid the discovery adapter's LinkedIn
    # /jobs/view restriction: company sites and professional profiles are valid.
    response = _paid(provider, store, scope, run_id, 'search', CREDIT,
        {'query': query, 'search_depth': 'basic', 'include_domains': []},
        lambda key: tavily_search.search(query, [], api_key=key))
    sources = {}
    for row in response['results'][:10]:
        if not isinstance(row, dict) or not isinstance(row.get('url'), str) or not public_url(row['url']) or not isinstance(row.get('content'), str):
            continue
        url = row['url']
        sources[url] = {'id': source_id(url), 'url': url, 'title': str(row.get('title', ''))[:300],
            'content': row['content'][:4000], 'source': 'tavily', 'read_status': 'not_read', 'fetched_at': now()}
    rows = list(sources.values())
    store.put(scope, 'research_search', key, {'query': query, 'sources': rows, 'fetched_at': now()})
    store.event(scope, run_id, 'web_sources', {'sources': rows, 'purpose': 'research'})
    return rows


def read_sources(provider, rows, store, scope, run_id):
    pages, pending = {}, []
    for row in rows:
        cached = store.get(scope, 'research_source', row['id'])
        if cached and cached.get('url') == row['url'] and fresh(cached, 86400) and cached.get('read_status') == 'page_checked':
            pages[row['id']] = cached
            store.event(scope, run_id, 'source_reused', {'source_id': row['id'], 'url': row['url'], 'fetched_at': cached['fetched_at']})
        else:
            pending.append(row)
    if pending:
        urls = [r['url'] for r in pending]
        response = _paid(provider, store, scope, run_id, 'extract', math.ceil(len(pending)/5) * CREDIT,
            {'urls': urls, 'extract_depth': 'basic'}, lambda key: tavily_search.extract(urls, api_key=key))
        observed = {r.get('url'): r.get('raw_content') for r in response['results'] if isinstance(r, dict) and r.get('url') in urls}
        for row in pending:
            content = observed.get(row['url'])
            page = checked_source(row, content) if isinstance(content, str) else {**row, 'content': '', 'read_status': 'unreadable', 'rejection_reason': 'Source extraction failed', 'fetched_at': now()}
            pages[row['id']] = page
            if page['read_status'] == 'page_checked':
                store.put(scope, 'research_source', row['id'], page)
    result = [pages[row['id']] for row in rows]
    store.event(scope, run_id, 'source_checks', {'pages': result, 'purpose': 'research'})
    return result

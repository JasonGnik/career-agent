"""Evidence from checked job postings and recent public pages in this workspace."""
import hashlib
import re
from datetime import datetime, timezone
from .discovery import public_url
from .store import now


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


def saved_sources(store, scope, job):
    pages = {}
    for row in store.all(scope, 'research_source'):
        url = row.get('url')
        if (isinstance(url, str) and public_url(url) and row['id'] == source_id(url)
                and row.get('read_status') == 'page_checked' and isinstance(row.get('content'), str)
                and fresh(row, 86400)):
            pages[row['id']] = {k: row.get(k) for k in ('id', 'url', 'title', 'content', 'read_status', 'fetched_at')}
    for posting in [*store.all(scope, 'job'), job]:
        url, text = posting.get('url'), posting.get('posting_text')
        if (posting.get('company') != job['company'] or posting.get('availability') != 'page_checked'
                or posting.get('review_status') == 'blocked' or posting.get('is_fixture')
                or not isinstance(url, str) or not public_url(url) or not isinstance(text, str)):
            continue
        sid = source_id(url)
        page = checked_source({'id': sid, 'url': url, 'title': posting.get('title')}, text)
        if page['read_status'] == 'page_checked':
            pages[sid] = {**page, 'fetched_at': posting.get('last_checked_at')}
    return pages


def search_sources(query, saved):
    words = set(re.findall(r'\w+', query.casefold()))
    matches = []
    for page in saved.values():
        text = f"{page.get('title')} {page['content']}"
        if words.intersection(re.findall(r'\w+', text.casefold())):
            matches.append({k: page.get(k) for k in ('id', 'url', 'title', 'fetched_at')})
    return matches[:10]


def read_sources(rows, saved):
    pages = []
    for row in rows:
        page = saved.get(row['id'])
        if not page or page['url'] != row['url']:
            page = {**row, 'content': '', 'read_status': 'unreadable',
                    'rejection_reason': 'No checked copy of this page is available in the workspace'}
        pages.append(page)
    return pages

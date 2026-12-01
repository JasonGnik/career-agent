"""Resolve one public Freehire hop. Never request its destination."""
import re
from threading import Lock
from time import monotonic, sleep
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from ..ats_schema import parse_deck_posting
from ..discovery import public_url

SUPPORTED = ('greenhouse', 'ashby', 'lever', 'workday')
_lock = Lock()
_next = 0.
_retry_after = 0.


def demo_board(company='', token='', url=''):
    posting = parse_deck_posting(url)
    return any(re.sub(r'[\s_-]+', '', name.casefold()) in {'demo','test','leverdemo'}
               for name in (company, (token or '').rsplit('/',1)[-1], posting.board if posting else '') if name)


def go_link(url):
    if not public_url(url):
        return None
    parts = urlsplit(url)
    match = re.fullmatch(r'/(?:jobs|api/v1/go)/([\w-]+)/?', parts.path)
    if parts.hostname == 'freehire.me' and match:
        source = dict(parse_qsl(parts.query)).get('src')
        suffix = '?' + urlencode({'src': source}) if source in ('web','api','assistant','mcp','ojcp','email','telegram') else ''
        return 'https://freehire.me/api/v1/go/' + match[1] + suffix
    return None


def destination(url, apply_url='', *, transport=None, direct_apply=False):
    global _next, _retry_after
    hop = None if direct_apply else go_link(apply_url) or go_link(url)
    if hop:
        with _lock:
            if monotonic() < _retry_after:
                raise ValueError('Freehire asked to retry later.')
            sleep(max(0., _next - monotonic()))
            _next = monotonic() + .8
        with httpx.Client(transport=transport, follow_redirects=False, trust_env=False, timeout=5) as client:
            result = client.get(hop)
        if result.status_code == 429:
            with _lock:
                _retry_after = monotonic() + 60
        if not result.is_redirect:
            raise ValueError('Freehire did not return an employer redirect.')
        url = result.headers.get('location', '')
    if not public_url(url):
        raise ValueError('Employer link is unavailable.')
    parts = urlsplit(url)
    query = urlencode([(k,v) for k,v in parse_qsl(parts.query, keep_blank_values=True)
                       if not k.casefold().startswith('utm_')])
    url = urlunsplit(parts._replace(query=query, fragment=''))
    posting = parse_deck_posting(url)
    ats = posting.ats if posting else 'other'
    for domain, label in [('myworkdayjobs.com','workday'), ('workday.com','workday'), ('icims.com','icims'),
                          ('smartrecruiters.com','smartrecruiters')]:
        if parts.hostname == domain or parts.hostname.endswith('.' + domain):
            ats = label
    return {'employer_url': url, 'ats': ats}

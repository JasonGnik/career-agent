"""Bounded, unauthenticated GETs for Finder's direct search adapters."""
import httpx


def read_public(url, params=None, *, transport=None):
    if httpx.URL(url).userinfo:
        raise ValueError('Unexpected credentials in public endpoint')
    # A fresh client discards Set-Cookie. Never follow a redirect to an account or another endpoint.
    with httpx.Client(transport=transport, follow_redirects=False, trust_env=False, timeout=10) as client:
        with client.stream('GET', url, params=params) as response:
            response.raise_for_status()
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > 4_000_000:
                    raise ValueError('Public source response exceeded size limit')
    return bytes(data)


def feed_result(budget, board, scanned, matched, error=None, *, off_title=0):
    errors = []
    if error is not None:
        status = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None
        reason = f'HTTP {status}' if status else 'Source unavailable or returned unreadable listings'
        errors.append(dict(reason=reason, http_status=status, error_type=type(error).__name__))
        budget.event('feed_error', board=board, board_token=board, **errors[0])
    budget.event('feed_fetch', board=board, scanned=scanned, title_matches=matched, off_title=off_title, errors=errors)

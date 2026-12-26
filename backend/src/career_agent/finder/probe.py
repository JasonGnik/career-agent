"""Check one opening via public ATS data or a read-only employer posting page."""
import ipaddress
import json
import re
import socket
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from time import monotonic, time
from urllib.parse import urlsplit

import httpx

from ..ats_schema import parse_deck_posting
from ..discovery import public_url
from ..job_identity import SMARTRECRUITERS_HOST, SMARTRECRUITERS_PATH
from ..posting_guard import clean_posting
from .criteria import CLOSED_NOTICE, JobRecord


ASHBY_STATUS = """query ApiJobPosting($organizationHostedJobsPageName:String!, $jobPostingId:String!) {
  jobPosting(organizationHostedJobsPageName:$organizationHostedJobsPageName, jobPostingId:$jobPostingId) {
    id title isListed applicationDeadline
  }
}"""
CLOSED = re.compile(r'no longer (?:accepting|available|open)|(?:job|position|role|posting) '
                    r'(?:(?:is |has been |was )?(?:closed|filled|expired|removed)|not found)', re.I)
WORKABLE = re.compile(r'/(?:([a-zA-Z0-9_-]+)/)?j/([a-zA-Z0-9]{5,32})/?')
DNS = ThreadPoolExecutor(max_workers=4, thread_name_prefix='finder-dns')


def _read(client, url, deadline, **kwargs):
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise ValueError('Posting check timed out')
    with client.stream('GET', url, timeout=min(3, remaining), **kwargs) as response:
        response.raise_for_status()
        body = bytearray()
        for chunk in response.iter_bytes():
            body.extend(chunk)
            if len(body) > 1_000_000 or monotonic() > deadline:
                raise ValueError('Posting check exceeded its limit')
        return body


def _closed(visible):
    return CLOSED_NOTICE.search(visible) or CLOSED.search(' '.join(visible.split()))


def _open(row, job_id):
    deadline = row.get('application_deadline') or row.get('applicationDeadline')
    if deadline and datetime.fromisoformat(deadline).timestamp() < time():
        return False
    title = row.get('title') or row.get('text')
    description = row.get('content') or row.get('descriptionPlain') or ''
    return (str(row.get('id')) == job_id and bool(title)
            and row.get('isListed') is not False and row.get('active') is not False
            and row.get('status', '').casefold() not in ('closed', 'inactive', 'expired', 'archived')
            and not _closed(clean_posting(title + '\n' + description)[0]))


def _page_open(job, page):
    text, _ = clean_posting(page.decode('utf-8', 'replace').replace('><', '> <'))
    return (not _closed(text) and job.title.casefold() in text.casefold()
            and bool(re.search(r'\bapply\b', text, re.I)))


def _employer_page(job, read):
    url = httpx.URL(job.url)
    host = url.raw_host.decode('ascii')
    if (parse_deck_posting(job.url)
            or (host == SMARTRECRUITERS_HOST and SMARTRECRUITERS_PATH.fullmatch(url.path))
            or (host == 'apply.workable.com' and WORKABLE.fullmatch(url.path))
            or (re.fullmatch(r'[a-z0-9-]+\.icims\.com', host)
                and re.fullmatch(r'/jobs/\d+/[\w-]+/job/?', url.path))):
        return _page_open(job, read(url))

    if (not re.fullmatch(r'[a-z0-9.-]+\.[a-z]{2,}', host)
            or set(host.split('.')) & {'linkedin', 'licdn', 'lnkd', 'freehire', 'greenhouse', 'icims',
                                      'ashbyhq', 'lever', 'myworkdayjobs', 'smartrecruiters', 'workable'}
            or not re.fullmatch(r'/(?:jobs?|careers?|positions?|openings?)/[a-z0-9_-]+/?', url.path, re.I)
            or url.path.rstrip('/').split('/')[-1].lower() in ('all', 'search', 'list', 'jobs', 'openings')):
        return False

    # Connect to the checked IP. Keep the employer hostname for HTTP and TLS verification.
    lookup = DNS.submit(socket.gethostbyname, host)
    try:
        address = ipaddress.IPv4Address(lookup.result(timeout=1))
    finally:
        lookup.cancel()
    if not address.is_global or address.is_multicast:
        return False
    page = read(url.copy_with(host=str(address)), headers={'Host': host}, extensions={'sni_hostname': host})
    return _page_open(job, page)


def _status(job, read):
    """Return None when no status API is available."""
    if posting := parse_deck_posting(job.url):
        url = posting.source_url
        if posting.ats == 'ashby':
            variables = dict(organizationHostedJobsPageName=posting.board, jobPostingId=posting.job_id)
            params = dict(op='ApiJobPosting', operationName='ApiJobPosting', query=ASHBY_STATUS,
                          variables=json.dumps(variables))
            body = json.loads(read(url, params=params))
            if body.get('errors'):
                return None
            row = body['data']['jobPosting']
            return row is not None and _open(row, posting.job_id)
        if posting.ats == 'greenhouse':
            url = url.partition('?')[0]
            if '.eu.' in posting.host:
                url = url.replace('boards-api.', 'boards-api.eu.')
        row = json.loads(read(url))
        if posting.ats == 'workday':
            info = row['jobPostingInfo']
            return (bool(info.get('title')) and info.get('isExpired') is not True
                    and not _closed(clean_posting(info.get('jobDescription'))[0]) and info.get('canApply') is not False
                    and (info.get('canApply') is True or info.get('isExpired') is False))
        return _open(row, posting.job_id)

    parts = urlsplit(job.url)
    if parts.hostname == SMARTRECRUITERS_HOST and (m := SMARTRECRUITERS_PATH.fullmatch(parts.path)):
        row = json.loads(read(f'https://api.smartrecruiters.com/v1/companies/{m[1]}/postings/{m[2]}'))
        return str(row.get('id')) == m[2] and row.get('active') is True and row.get('visibility') == 'PUBLIC'
    if parts.hostname == 'apply.workable.com' and (m := WORKABLE.fullmatch(parts.path)):
        board = m[1] or job.board.partition('workable:')[2]
        if not board:
            return None
        if not re.fullmatch(r'[a-zA-Z0-9_-]+', board):
            return False
        row = json.loads(read(f'https://apply.workable.com/api/v2/accounts/{board}/jobs/{m[2]}'))
        return row.get('shortcode') == m[2] and row.get('state') == 'published' and not row.get('isInternal')
    return None


def _check(job, read):
    try:
        result = _status(job, read)
        if result is not None:
            return result
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 429:
            return None
        if exc.response.status_code in (404, 410) or exc.response.is_redirect:
            return False
    except json.JSONDecodeError:
        pass
    return _employer_page(job, read)


def is_live(job: JobRecord, *, transport=None) -> bool | None:
    """None means the check was inconclusive. Retry on the next refresh."""
    if not public_url(job.url):
        return False
    deadline = monotonic() + 5
    with httpx.Client(transport=transport, trust_env=False, follow_redirects=False) as client:
        def read(url, **kwargs):
            return _read(client, url, deadline, **kwargs)

        try:
            return _check(job, read)
        except httpx.HTTPStatusError as exc:
            return False if exc.response.status_code in (404, 410) else None
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError, KeyError, AttributeError, RecursionError,
                OSError, OverflowError):
            return None

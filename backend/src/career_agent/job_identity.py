"""Source aliases for the same requisition; never merge on title/company alone."""
import hashlib
import re
from urllib.parse import urlsplit, parse_qs, parse_qsl, urlencode, urlunsplit

TRACKING = {'trk', 'trackingid', 'refid', 'ref', 'source', 'src', 'gh_src', 'lever-source'}


# Public SmartRecruiters links can append a human-readable title to the posting ID.
SMARTRECRUITERS_HOST = 'jobs.smartrecruiters.com'
SMARTRECRUITERS_PATH = re.compile(
    r'/([A-Za-z0-9_-]{1,80})/([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}|[0-9]+)'
    r'(?:-[^/]+)?/?'
)


def canonical_posting(url):
    try:
        p = urlsplit(url)
        host = (p.hostname or '').lower()
        if p.scheme not in {'https', 'http'} or not host or p.username or p.password:
            return None
        path = p.path.rstrip('/')
        if host == 'linkedin.com' or host.endswith('.linkedin.com'):
            m = re.fullmatch(r'/jobs/view/(?:[^/]*-)?(\d{5,})', path)
            return f'linkedin:{m[1]}' if m else None
        if host in {'boards.greenhouse.io', 'job-boards.greenhouse.io', 'boards.eu.greenhouse.io', 'job-boards.eu.greenhouse.io'}:
            m = re.fullmatch(r'/([^/]+)/jobs/(\d+)', path)
            if m:
                region = 'eu:' if '.eu.' in host else ''
                return f'greenhouse:{region}{m[1].casefold()}:{m[2]}'
        if host == SMARTRECRUITERS_HOST and (m := SMARTRECRUITERS_PATH.fullmatch(path)):
            return f'smartrecruiters:{m[1].casefold()}:{m[2].casefold()}'
        if host in {'jobs.ashbyhq.com', 'jobs.lever.co', 'jobs.eu.lever.co'}:
            parts = path.strip('/').split('/')
            if len(parts) in {2, 3} and (len(parts) == 2 or parts[2] in {'application', 'apply'}):
                return f'{host}:{parts[0].casefold()}:{parts[1]}'
        # Keep unknown query keys: they can identify genuinely different jobs.
        query = urlencode(sorted((k,v) for k,v in parse_qsl(p.query, keep_blank_values=True)
                                 if k.casefold() not in TRACKING and not k.casefold().startswith('utm_')))
        return urlunsplit((p.scheme.lower(), p.netloc.lower(), path, query, ''))
    except (ValueError, TypeError):
        return None


def web_job_id(url):
    """Keep a public posting's source ID stable across index and employer-feed discoveries."""
    return 'web:' + hashlib.sha256(canonical_posting(url).encode()).hexdigest()[:24]


def job_identity_keys(job):
    urls = [job.get('url'), job.get('application_url')]
    urls.extend(a.get('url') for a in job.get('source_aliases', []) if isinstance(a, dict))
    return {key for url in urls if url for key in [canonical_posting(url)] if key}


def equivalent_jobs(left, right):
    return bool(job_identity_keys(left) & job_identity_keys(right))


def identity_metadata(job, page):
    """Accept application destinations only from observed source metadata."""
    urls = [{'url': page['url'], 'source': page.get('source', 'web')}]
    destination = page.get('application_url')
    if destination and canonical_posting(destination):
        urls.append({'url': destination, 'source': 'observed_posting_destination'})
    return {'canonical_job_key': canonical_posting(destination or page['url']), 'source_aliases': urls,
            **({'application_url': destination} if destination else {})}

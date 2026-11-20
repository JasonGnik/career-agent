"""Search transport policy, separate from the agent's choice of query."""
import re
from urllib.parse import urlsplit


def linkedin_host(host):
    return host == 'linkedin.com' or host.endswith('.linkedin.com')


def linkedin_only(domains):
    return bool(domains) and all(linkedin_host(d.lower()) for d in domains)


def search_request(query, domains, posted_within_days=None):
    # Path scoping reduces directory pages; local validation still checks results.
    return {'query': query, 'search_depth': 'basic', 'max_results': 10,
            'auto_parameters': False, 'include_answer': False,
            'include_raw_content': False, 'include_usage': True,
            'include_domains': ['linkedin.com/jobs/view'] if linkedin_only(domains) else domains,
            **({'time_range': {1: 'day', 7: 'week', 30: 'month'}[posted_within_days]}
               if posted_within_days in (1, 7, 30) else {})}


def posting_identity(url):
    from .job_identity import canonical_posting
    return canonical_posting(url)


def rejection_reason(url, content, domains):
    host = (urlsplit(url).hostname or '').lower()
    if domains and not any(host == d.lower() or host.endswith('.' + d.lower()) for d in domains):
        return 'Outside selected source domains'
    if linkedin_host(host) and posting_identity(url) is None:
        return 'LinkedIn directory/profile, not an individual job posting'
    if re.search(r'no longer accepting applications|this job (?:was|has been) removed|'
                 r'(?:this )?(?:job|position) (?:has expired|is no longer available|has been filled)', content, re.I):
        return 'Closure signal in search excerpt'
    return None

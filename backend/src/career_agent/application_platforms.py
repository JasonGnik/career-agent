"""Platform capabilities are implementation claims, never a promise of site coverage."""
from urllib.parse import urlsplit

HOSTS = {
    'ashby': ('jobs.ashbyhq.com',),
    'greenhouse': ('job-boards.greenhouse.io', 'boards.greenhouse.io'),
    'linkedin': ('linkedin.com',),
    'workday': ('myworkdayjobs.com',),
    'icims': ('icims.com',),
    'paycom': ('paycomonline.net',),
    'adp': ('adp.com',),
    'rippling': ('ats.rippling.com',),
}


def platform_for(url):
    host = (urlsplit(url).hostname or '').lower()
    return next((name for name, hosts in HOSTS.items()
                 if any(host == h or host.endswith('.' + h) for h in hosts)), 'custom')


def capabilities(url):
    name = platform_for(url)
    return {'platform': name, 'inspection': 'generic_accessible_dom',
            'account_handling': 'bounded_email_password_forms',
            'confirmation': 'job_bound_receipt_required',
            'coverage': 'offline_contract_tested_live_coverage_incomplete',
            'human_verification': 'handoff_no_bypass'}

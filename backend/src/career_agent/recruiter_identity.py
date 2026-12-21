"""Compare observed employer identities. Never derive a website from a company name."""
import re
from urllib.parse import urlsplit

from .finder.job_key import ATS_HOSTS
from .recruiter_ranking import PUBLIC_MAIL, clean, employer_match

SHARED_HOSTS = (*ATS_HOSTS, *PUBLIC_MAIL, 'freehire.me', 'workday.com', 'indeed.com',
                'glassdoor.com', 'google.com', 'facebook.com', 'instagram.com', 'x.com', 'youtube.com')


def identity(*links):
    result = {}
    for value in links:
        if not isinstance(value, str) or not value.strip():
            continue
        value = value.strip()
        try:
            url = urlsplit(value if '://' in value else 'https://' + value)
            host = (url.hostname or '').removeprefix('www.').rstrip('.')
        except ValueError:
            continue
        if url.scheme not in ('https', 'http') or url.netloc.casefold() != url.hostname:
            continue
        if not re.fullmatch(r'(?:[a-z0-9-]+\.)+[a-z]{2,63}', host):
            continue
        if host == 'linkedin.com' or host.endswith('.linkedin.com'):
            match = re.match(r'/company/([a-z0-9_-]+)(?:/|$)', url.path, re.I)
            if not match:
                continue
            key, value = 'linkedin', 'linkedin.com/company/' + match[1].casefold()
        elif any(host == site or host.endswith('.' + site) for site in SHARED_HOSTS):
            continue
        else:
            key, value = 'domain', host
        if key in result and result[key] != value:
            return {}
        result[key] = value
    return result


def posting_identity(job):
    explicit = identity(job.get('company_url'), job.get('company_domain'), job.get('company_website'),
                        job.get('company_linkedin_url'))
    if explicit:
        return explicit
    # A posting can mention clients, partners and service providers. Require a unique
    # first-party link or email domain that also names the employer.
    links = re.findall(r'(?:https?://|www\.|@)[\w./-]+', clean(job.get('description'), 100_000), re.I)
    links.extend([job.get('employer_url'), job.get('url')])
    observed = []
    for link in links:
        for value in identity(link.lstrip('@') if isinstance(link, str) else '').values():
            name = value.rsplit('/', 1)[-1].removeprefix('careers.').removeprefix('jobs.')
            if employer_match(clean(job.get('company') or job.get('employer')), name):
                observed.append(value)
    return identity(*observed)


def current_identity(profile):
    employer = profile.get('currentCompany') or profile.get('company')
    current = employer if isinstance(employer, dict) else {}
    links = [profile.get(k) for k in ('currentCompanyDomain', 'currentCompanyWebsite', 'currentCompanyLinkedinUrl',
                                      'companyWebsite', 'companyDomain', 'companyLinkedinUrl', 'companyUrl')]
    links.extend(current.get(k) for k in ('domain', 'website', 'linkedinUrl'))
    company = clean(current.get('name') or employer)
    roles = profile.get('experience')
    for role in roles if isinstance(roles, list) else ():
        if not isinstance(role, dict) or not employer_match(clean(role.get('company')), company):
            continue
        if role.get('isCurrent') is False or clean(role.get('endDate')).casefold() not in ('', 'present', 'current'):
            continue
        if role.get('isCurrent') is True or 'endDate' in role:
            links.extend(role.get(k) for k in ('companyDomain', 'companyWebsite', 'companyLinkedinUrl', 'companyUrl'))
    return identity(*links)


def proof(expected, actual):
    common = expected.keys() & actual.keys()
    if common and all(expected[key] == actual[key] for key in common):
        return expected['domain'] if 'domain' in common else expected['linkedin']
    return ''

"""Compare observed employer identities. Never derive a website from a company name."""
import re
from urllib.parse import parse_qs, urlsplit

from .ats_schema import ASHBY, BOARD, GREENHOUSE, LEVER
from .finder.job_key import ATS_HOSTS, employer_name, readable_company
from .recruiter_ranking import PUBLIC_MAIL, clean, employer_match

SHARED_HOSTS = (*ATS_HOSTS, *PUBLIC_MAIL, 'freehire.me', 'workday.com', 'myworkdaysite.com', 'indeed.com',
                'glassdoor.com', 'google.com', 'facebook.com', 'instagram.com', 'x.com', 'youtube.com')

PATH_TENANTS = {**dict.fromkeys(GREENHOUSE, 'greenhouse'), **dict.fromkeys(LEVER, 'lever'),
                ASHBY: 'ashby', 'jobs.smartrecruiters.com': 'smartrecruiters',
                'apply.workable.com': 'workable', 'jobs.jobvite.com': 'jobvite'}


def posting_tenant(job):
    """A shared board identifies a search scope, never a corporate website."""
    for key in ('employer_url', 'url', 'apply_url', 'application_url'):
        value = job.get(key)
        if not isinstance(value, str):
            continue
        try:
            url = urlsplit(value)
            host = url.hostname or ''
            if url.scheme != 'https' or url.username is not None or url.port not in (None, 443):
                continue
        except ValueError:
            continue
        if provider := PATH_TENANTS.get(host):
            tenant = url.path.strip('/').split('/')[0]
            if host in GREENHOUSE and tenant == 'embed':
                tenant = parse_qs(url.query).get('for', [''])[0]
        elif match := re.fullmatch(r'([a-z0-9-]+)(?:\.wd\d+)?\.(?:myworkdayjobs|workday)\.com', host):
            provider, tenant = 'workday', match[1]
        elif host.endswith('.myworkdaysite.com') and url.path.startswith('/recruiting/'):
            provider, tenant = 'workday', url.path.split('/')[2]
        elif match := re.fullmatch(r'([a-z0-9-]+)\.(icims\.com|recruitee\.com|eightfold\.ai|taleo\.net)', host):
            provider, tenant = match[2].partition('.')[0], match[1]
            if provider == 'icims':
                tenant = re.sub(r'^(?:careers|jobs)-|-(?:careers|jobs)$', '', tenant)
        else:
            continue
        if re.fullmatch(BOARD, tenant) and tenant.casefold() not in {'jobs', 'careers', 'www', 'api'}:
            return f'{provider}:{tenant.casefold()}'
    return ''


def posting_company(job):
    company = employer_name(clean(job.get('company')), clean(job.get('employer')))
    tenant = posting_tenant(job).partition(':')[2]
    if tenant and (not company or any(host in company.lower() for host in ATS_HOSTS)):
        company = tenant
    if tenant and company.casefold() == 'linkedin job wrapping':
        company = tenant.removesuffix('linkedin')
    if not company.islower():
        return company
    token = clean(job.get('company_token'))
    if re.fullmatch(BOARD, token) and re.sub(r'[-_]', '', token.casefold()) == company:
        company = readable_company(token, token=True)
    # Recover capitalization and word breaks only for an exact spelling in the posting.
    letters = re.sub(r'[ _-]', '', company)
    if re.fullmatch(r'[a-zA-Z0-9]{2,80}', letters):
        pattern = r'\b' + r'[ -]?'.join(letters) + r'\b'
        if match := re.search(pattern, clean(job.get('description'), 100_000), re.I):
            return match[0]
    return company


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
    company = posting_company(job)
    observed = []
    for link in links:
        for value in identity(link.lstrip('@') if isinstance(link, str) else '').values():
            name = value.rsplit('/', 1)[-1].removeprefix('careers.').removeprefix('jobs.')
            if employer_match(company, name):
                observed.append(value if '/' in value else name)
    if first_party := identity(*observed):
        return first_party
    return {'tenant': tenant} if (tenant := posting_tenant(job)) else {}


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
    common = expected.keys() & actual.keys() & {'domain', 'linkedin'}
    if common and all(expected[key] == actual[key] for key in common):
        return expected['domain'] if 'domain' in common else expected['linkedin']
    return ''

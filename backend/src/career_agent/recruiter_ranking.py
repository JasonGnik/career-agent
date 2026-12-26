"""Rank contact hypotheses using evidence from current employer and role."""
import re
from urllib.parse import urlsplit

from .finder.job_key import company_slug

RECRUITING = re.compile(r'\b(recruit(?:er|ing|ment)|talent acquisition|talent partner|(?:talent|technical) sourcer|head of talent)\b', re.I)
SUPPORTING = re.compile(r'\b(coordinator|assistant|operations|employer brand|intern|campus|university)\b', re.I)
LEADERSHIP = re.compile(r'\b(manager|director|head|vice president|vp|lead)\b', re.I)
FAMILIES = {
    'implementation': r'\b(implementation|onboarding|professional services)\b',
    'engineering': r'\b(software|engineer(?:s|ing)?|developer|backend|frontend|full[ -]stack|platform|infrastructure|sre|devops|technical)\b',
    'data': r'\b(data|machine learning|ml|ai|analytics|scientist|research)\b',
    'design': r'\b(design(?:er)?|ux|ui|creative)\b',
    'product': r'\b(product manage(?:r|ment)|product owner|product lead|head of product|product recruit\w*)\b',
    'sales': r'\b(sales|account executive|business development|go[ -]to[ -]market|gtm|revenue)\b',
    'marketing': r'\b(marketing|communications|growth market\w*)\b',
    'finance': r'\b(finance|financial|accounting|controller|treasury)\b',
    'people': r'\b(human resources|hr|people operations|people partner|recruiter|talent acquisition)\b',
    'operations': r'\b(operations|logistics|manufacturing|supply chain)\b',
    'security': r'\b(cybersecurity|security|infosec|appsec)\b',
    'customer success': r'\b(customer (?:success|support|experience)|client services)\b',
}
MANAGER_QUERY = {'implementation': 'Implementation Manager', 'engineering': 'Engineering Manager', 'data': 'Data Science Manager',
                 'design': 'Design Manager', 'product': 'Head of Product', 'sales': 'Sales Manager',
                 'marketing': 'Marketing Manager', 'finance': 'Finance Director', 'people': 'Head of People',
                 'operations': 'Operations Manager', 'security': 'Security Engineering Manager',
                 'customer success': 'Customer Success Manager'}
ROLE_TERMS = frozenset('backend frontend platform infrastructure devops mobile ios android security data machine'
                       ' learning sre design product enterprise commercial partnerships accounting finance support'.split())
PROFILE_PATH = re.compile(r'/in/[\w%.-]{1,200}/?', re.ASCII)
EMAIL_ADDRESS = re.compile(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+", re.I | re.ASCII)
PUBLIC_MAIL = frozenset({'gmail.com', 'yahoo.com', 'outlook.com', 'hotmail.com', 'icloud.com', 'aol.com',
                         'proton.me', 'protonmail.com', 'live.com', 'gmx.com', 'me.com', 'hey.com', 'mail.com'})


def clean(value, limit=200):
    return ' '.join(value.split())[:limit] if isinstance(value, str) else ''


def linkedin_url(value):
    if not isinstance(value, str):
        return ''
    try:
        url = urlsplit(value if '://' in value else 'https://' + value.lstrip('/'))
        host = url.hostname or ''
        if (url.scheme != 'https' or url.netloc != host or not re.fullmatch(r'(?:[a-z]{2,3}\.)?linkedin\.com', host)
                or not PROFILE_PATH.fullmatch(url.path)):
            return ''
    except ValueError:
        return ''
    return 'https://www.linkedin.com' + url.path.rstrip('/').casefold()


def employer_match(left, right):
    # Require exact normalized employer equality; fall back to text for non-Latin names.
    if not (left and right):
        return False
    return (company_slug(left) or left.casefold()) == (company_slug(right) or right.casefold())


def families(text):
    return {name for name, pattern in FAMILIES.items() if re.search(pattern, text, re.I)}


def role_families(job):
    return families(job['title'] + ' ' + job.get('team', ''))


def manager_title(job):
    matches = role_families(job)
    order = ('implementation', 'security', 'data', 'product', 'design', 'customer success', 'sales', 'marketing',
             'finance', 'operations', 'people', 'engineering')
    return next((MANAGER_QUERY[family] for family in order if family in matches), '')


def person(data):
    if not isinstance(data, dict):
        return None
    name = clean(data.get('name'))
    url = linkedin_url(data.get('linkedinUrl') or data.get('profile_url') or data.get('profileUrl'))
    if not (name and url):
        return None
    return {'name': name, 'linkedin_url': url, 'title': clean(data.get('title')),
            'company': clean(data.get('company')), 'headline': clean(data.get('headline'), 300),
            'location': clean(data.get('location'))}


def search_people(output):
    if isinstance(output, dict):
        output = next((output[k] for k in ('people', 'results', 'profiles') if isinstance(output.get(k), list)), None)
    return [candidate for row in output if (candidate := person(row))] if isinstance(output, list) else []


def profile_person(output, requested_url):
    if not isinstance(output, dict):
        return None
    row = output.get('profile', output)
    if not isinstance(row, dict):
        return None
    company = row.get('currentCompany') or row.get('company')
    candidate = person({**row, 'linkedinUrl': row.get('linkedinUrl') or row.get('profileUrl') or row.get('profile_url') or requested_url,
                        'title': row.get('currentTitle') or row.get('title'),
                        'company': company.get('name') if isinstance(company, dict) else company})
    if not candidate or candidate['linkedin_url'] != requested_url:
        return None
    for field in ('experience', 'education'):
        entries = row.get(field)
        candidate[field] = [entry for entry in entries[:30] if isinstance(entry, dict)] if isinstance(entries, list) else []
    return candidate


def rank(job, candidates):
    job_families = role_families(job)
    job_specialties = set(re.findall(r'\w+', job['title'].casefold())) & ROLE_TERMS
    location = clean(job.get('location')).split(',')[0].casefold()
    output = {}
    for row in candidates:
        if not employer_match(job['company'], row['company']) or not row['title']:
            continue
        title, headline = row['title'], row['headline']
        recruiter = bool(RECRUITING.search(title))
        candidate_families = families(RECRUITING.sub('', title + ' ' + headline))
        in_family = job_families & candidate_families
        supporting = bool(SUPPORTING.search(title))
        specialties_in_title = families(RECRUITING.sub('', title))
        if recruiter and re.search(r'\b(coordinator|assistant|intern)\b', title, re.I):
            continue
        if recruiter and job_families and specialties_in_title and not job_families & specialties_in_title:
            if not (re.search(r'\btechnical\b', title, re.I) and job_families & {'implementation', 'data', 'security'}):
                continue
        if not recruiter and not (in_family and LEADERSHIP.search(title) and families(title) & job_families):
            continue
        kind = 'recruiter' if recruiter else 'hiring_manager'
        evidence = [f"The search result lists {job['company']}.",
                    'Their current title is a recruiting role.' if recruiter else 'Their current title leads a related team.']
        score = 55 if recruiter else 44
        if in_family:
            score += 24
            evidence.append('Role focus overlaps with this job in ' + ', '.join(sorted(in_family)) + '.')
        specialties = job_specialties & set(re.findall(r'\w+', (title + ' ' + headline).casefold()))
        if specialties:
            score += min(18, 9 * len(specialties))
            evidence.append('Shared specialty: ' + ', '.join(sorted(specialties)) + '.')
        if location and location not in ('remote', 'anywhere') and location in row['location'].casefold():
            score += 4
            evidence.append('Their listed location overlaps with this job.')
        if supporting:
            score -= 18
        if row.get('profile_checked'):
            score += 8
            evidence[0] = f"Their public LinkedIn profile lists {job['company']} as their current employer."
        public = {k: row[k] for k in ('name', 'title', 'linkedin_url')}
        public.update(kind=kind, evidence=evidence,
                      confidence='likely' if in_family and row.get('profile_checked') and not supporting else 'possible')
        prior = output.get(row['linkedin_url'])
        if not prior or prior[0] < score:
            output[row['linkedin_url']] = (score, public, row)
    return sorted(output.values(), key=lambda entry: (-entry[0], entry[1]['linkedin_url']))


def verified_email(output, company, expected_domain=None):
    if not isinstance(output, dict) or output.get('verified') is not True:
        return ''
    email = clean(output.get('email'), 255)
    employer = output.get('employer')
    if not isinstance(employer, dict) or not EMAIL_ADDRESS.fullmatch(email):
        return ''
    domain = email.rsplit('@', 1)[1].casefold()
    reported_domain = clean(employer.get('domain')).lower().removeprefix('www.')
    name = clean(employer.get('name'))
    if domain in PUBLIC_MAIL or domain != reported_domain or (name and not employer_match(name, company)):
        return ''
    # Without an employer name, a domain alone can establish the match only if it names the company.
    return email if name or domain == expected_domain or employer_match(domain, company) else ''


def shared_evidence(profile, background, current_company):
    evidence = []
    for kind, name in background:
        if kind == 'school':
            values = [clean(row.get('school') or row.get('schoolName')) for row in profile['education']]
            if any(name.casefold() == school.casefold() for school in values):
                evidence.append(f'Shared school: {name}.')
        elif not employer_match(name, current_company):
            values = []
            for row in profile['experience']:
                end = clean(row.get('endDate')).casefold()
                current = row.get('isCurrent')
                if current is not True and end not in ('present', 'current', 'now') and (current is False or end):
                    values.append(clean(row.get('company') or row.get('companyName')))
            if any(employer_match(name, employer) for employer in values):
                evidence.append(f'Shared past employer: {name}.')
    return evidence

"""Finder's secondary identity for the same vacancy advertised at different URLs."""
import hashlib
import re
import unicodedata

from ..job_identity import canonical_posting

# Longest-first so job-boards.greenhouse.io is stripped before greenhouse.io.
ATS_HOSTS = (
    'job-boards.greenhouse.io', 'boards.greenhouse.io', 'greenhouse.io',
    'jobs.ashbyhq.com', 'ashbyhq.com',
    'jobs.lever.co', 'lever.co',
    'eightfold.ai',
    'myworkdayjobs.com', 'wd1.myworkdayjobs.com', 'wd5.myworkdayjobs.com',
    'smartrecruiters.com', 'icims.com', 'workable.com', 'recruitee.com',
    'jobvite.com', 'brassring.com', 'successfactors.com', 'taleo.net', 'ultipro.com',
)
TLDS = frozenset({
    'com', 'org', 'net', 'io', 'ai', 'co', 'us', 'uk', 'ca', 'au', 'de', 'fr',
    'app', 'cloud', 'dev', 'info', 'biz', 'xyz', 'me', 'edu',
})
LEGAL = frozenset({
    'inc', 'llc', 'ltd', 'limited', 'corp', 'corporation', 'company', 'the',
    'gmbh', 'ag', 'plc', 'lp', 'pc',
})


def _fold(value):
    return unicodedata.normalize('NFKD', (value or '').casefold())


def _lost_letters(value):
    folded = unicodedata.normalize('NFKD', (value or '').casefold())
    return any(c.isalpha() and not c.isascii() for c in folded)


def _tokens(words):
    return [w for w in words if w and w not in LEGAL]


def _from_host(host):
    host = host.removeprefix('www.')
    for ats in ATS_HOSTS:
        if host == ats:
            return []
        if host.endswith('.' + ats):
            host = host[:-(len(ats) + 1)]
            break
    labels = [label for label in host.split('.') if label]
    if len(labels) >= 2 and labels[-1] in {'uk', 'au', 'us'} and labels[-2] in {'co', 'com', 'org', 'net'}:
        labels = labels[:-2]
    elif len(labels) >= 2 and labels[-1] in TLDS:
        labels = labels[:-1]
    return _tokens(labels)


def normalize_company(name):
    """Lowercase brand tokens: drop ATS hosts, trailing TLDs, and legal suffixes.

    'Arcadis Inc.' and 'arcadis.eightfold.ai/arcadis.com' both become 'arcadis'.
    """
    text = _fold(re.sub(r'(?<=\w)llcdba(?=\w)', ' LLC dba ', name or '', flags=re.I)).replace('\\', '/')
    text = re.sub(r'https?://', ' ', text)
    seen, tokens = set(), []
    for part in re.split(r'[/|,;]+', text):
        part = part.strip(' .')
        if not part:
            continue
        if ' ' not in part and '.' in part:
            words = _from_host(part)
        else:
            words = _tokens(re.findall(r'[a-z0-9]+', part.encode('ascii', 'ignore').decode()))
        for word in words:
            if word not in seen:
                seen.add(word)
                tokens.append(word)
    if tokens:
        # Only terminal, distinctive legal forms with a substantial brand stem.
        # Short names such as Zinc and words ending in 'co' or 'ag' stay intact.
        tokens[-1] = re.sub(r'(?<=[a-z0-9]{4})(?:llc|inc|corp|ltd)$', '', tokens[-1])
    if len(tokens) > 1 and tokens[-1] in {'ai', 'ml', 'labs'}:
        tokens.pop()
    return '-'.join(tokens)


def company_slug(name):
    return normalize_company(name).replace('-', '')


def _title_slug(title):
    folded = _fold(title).replace('c++', 'cplusplus').replace('c#', 'csharp')
    folded = re.sub(r'\bre-?post(?:ed|ing)?\b[\W_]*$', '', folded)
    folded = re.sub(r'(?:[(\[|–—]|\s-)\s*(?:fully )?remote[\W_]*$', '', folded)
    return '-'.join(re.findall(r'[a-z0-9]+', folded.encode('ascii', 'ignore').decode()))


def job_key(company, title, url='', provider_id=''):
    company_part = company_slug(company)
    title_part = _title_slug(title)
    # Ignore spacing and punctuation variations in employer names.
    parts = [company_part, title_part]
    slug = '_'.join(parts)
    if _lost_letters(company) or _lost_letters(title) or not all(parts):
        identity = provider_id or canonical_posting(url) or ((company or '') + '\n' + (title or ''))
        slug += '-' + hashlib.sha256(identity.encode()).hexdigest()[:16]
    if len(slug) > 120:
        slug = slug[:103].rstrip('-_') + '-' + hashlib.sha256(slug.encode()).hexdigest()[:16]
    return slug


INTERMEDIARIES = frozenset({
    'jobgether', 'truetalentsolutionspartners', 'clera', 'talentful', 'pearvc',
    'roberthalf', 'randstad', 'adecco', 'aerotek', 'insightglobal', 'teksystems',
    'kforce', 'apexsystems', 'kellyservices', 'manpowergroup', 'michaelpage',
    'motionrecruitment', 'cybercoders', 'jobot', 'haysrecruitment',
})
PLACEMENT = re.compile(
    r"\b(?:on behalf of (?:a |an |our |the )?(?:partner company|partner organization|hiring partner)"
    r"|(?:listed|posted|hiring|recruiting|seeking|advertised|shared) [^.\n]{0,80}on behalf of (?:a |our |the )?client"
    r"|on our client['’]s behalf"
    r"|our (?:client|partner(?: company)?) is (?:currently )?(?:hiring|seeking|looking for|recruiting)"
    r"|(?:hiring|recruiting) for (?:one of )?(?:a |our )clients?"
    r"|(?:listed|advertised|posted) by [^.\n]{1,80}on behalf of\b"
    r"|as (?:their|the) recruiting partner"
    r"|(?:we are|we['’]re) (?:a |an )?(?:leading )?(?:staffing|recruitment|recruiting) (?:firm|agency)"
    r"|about the client\s*[-:]+\s*our client"
    r"|join [^\n.]{0,60}talent network [^\n.]{0,80}(?:portfolio compan(?:y|ies)|vc-backed startups))\b")


def board_employer(name, description=''):
    label = re.sub(r'[-_]+', ' ', name or '').strip()
    label = re.sub(r'[, ]+(?:llc|inc|corp|ltd)\.?$', '', label, flags=re.I)
    if (company_slug(name) in INTERMEDIARIES
            or re.fullmatch(r'(?:energy\s*jobline(?:\s*zr)?|ziprecruiter|lensa|talent\.com|'
                            r'adzuna|jooble|jobrapido|jobilize|grabjobs|indeed(?:\.com)?|glassdoor)', label, re.I)
            or re.search(r'\b(?:job\s*boards?|staffing|(?:recruiting|recruitment) (?:agency|group|partners|services))\b',
                         label, re.I)):
        return True
    return bool(description and PLACEMENT.search(description.lower()))


def employer_name(*candidates):
    names = [name.strip() for name in candidates if isinstance(name, str) and name.strip()]
    return next((name for name in names if not board_employer(name)), names[0] if names else '')


def readable_company(name, *, token=False):
    # Slug-only labels can expose word boundaries, including a joined legal DBA marker.
    if ' ' in name or not re.fullmatch(r'[\w-]+', name):
        return name
    label = re.sub(r'(?<=\w)llcdba(?=\w)', ' LLC dba ', name, flags=re.I)
    if token:
        label = re.sub(r'(?<=[a-z0-9])(?=[A-Z][a-z])', ' ', label)
    if token or name.islower():
        label = re.sub(r'[-_]+', ' ', label)
        if label != name:
            return ' '.join(word.capitalize() if word.islower() and word != 'dba' else word for word in label.split())
    return label

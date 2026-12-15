"""Offline occupational matching. Only an explicit conflict rules a role out."""

import re
from dataclasses import dataclass
from functools import lru_cache

# The first phrase names the function. Aliases also serve as sourcing queries.
_ROLES = (
    ('recruiter', 'recruiting', 'recruitment', 'talent acquisition', 'talent sourcer'),
    ('product marketing', 'product marketer', 'PMM', 'product marketing manager', 'product marketing director'),
    ('product operations', 'product ops', 'product operations manager', 'product ops manager',
     'product operations director'),
    ('product support', 'product support manager', 'product support specialist'),
    ('product sales', 'product sales manager'),
    ('product manager', 'product management', 'product owner', 'product lead', 'head of product',
     'director of product', 'VP product'),
    ('project manager', 'project management', 'project lead', 'project coordinator'),
    ('program manager', 'program management', 'program lead', 'technical program manager', 'TPM'),
    ('campaign manager', 'campaign management', 'campaign lead', 'campaign specialist',
     'marketing campaign manager'),
    ('marketing manager', 'marketing lead', 'head of marketing', 'marketing director'),
    ('people manager', 'people management', 'team manager', 'team supervisor'),
    ('human resources', 'people operations', 'people ops', 'HR business partner', 'HRBP',
     'people operations manager', 'people ops manager'),
    ('operations', 'ops', 'operations manager', 'director of operations', 'head of operations',
     'chief operating officer', 'COO', 'operations management'),
    ('business operations', 'BizOps', 'business ops'),
    ('IT operations', 'technology operations', 'infrastructure operations'),
    ('marketing operations', 'marketing ops'),
    ('warehouse operations', 'warehouse manager', 'warehouse supervisor', 'warehouse director'),
    ('logistics', 'supply chain', 'distribution manager'),
    ('manufacturing operations', 'plant manager', 'factory manager'),
    ('office assistant', 'administrative assistant', 'executive assistant'),
    ('store manager', 'retail manager', 'store management'),
    ('sales operations', 'sales ops', 'salesops', 'revenue operations', 'revenue ops',
     'RevOps', 'sales analyst', 'sales compensation', 'sales planning'),
    ('sales enablement', 'sales training', 'sales support', 'sales coordinator', 'sales trainer',
     'sales enablement manager', 'sales enablement director'),
    ('CRM administration', 'salesforce administrator', 'salesforce admin', 'CRM administrator'),
    ('sales engineer', 'solutions engineer', 'presales engineer'),
    ('account manager', 'account management', 'client relationship manager'),
    ('accountant', 'accounting', 'bookkeeper', 'bookkeeping', 'CPA'),
    ('sales', 'sales manager', 'sales director', 'sales representative', 'sales rep'),
    ('business development', 'business development manager', 'business development executive'),
    ('sales executive', 'account executive', 'AE'),
    ('sales development', 'sales development representative', 'business development representative',
     'SDR', 'BDR', 'lead generation specialist'),
    ('sales leadership', 'head of sales', 'sales team leader', 'sales team manager',
     'sales leader', 'sales team lead', 'sales people manager',
     'VP sales', 'vice president sales', 'chief sales officer'),
    ('customer success', 'client success', 'CSM'),
    ('customer support', 'customer service', 'client support'),
    ('implementation manager', 'implementation lead', 'implementation consultant'),
    ('product designer', 'product design', 'UX designer', 'UI designer', 'user experience designer'),
    ('graphic designer', 'visual designer'),
    ('user researcher', 'UX researcher', 'user experience researcher'),
    ('technology', 'information technology', 'IT'),
    ('engineering', 'engineer'),
    ('technical support', 'IT support', 'help desk', 'helpdesk', 'desktop support', 'service desk'),
    ('systems administrator', 'system administrator', 'sysadmin'),
    ('software engineer', 'software developer', 'software engineering', 'software development', 'SWE', 'SDE',
     'backend engineer', 'frontend engineer', 'fullstack engineer', 'backend developer',
     'frontend developer', 'fullstack developer', 'web developer', 'mobile developer',
     'mobile engineer', 'iOS developer', 'android developer'),
    ('engineering manager', 'head of engineering', 'director of engineering'),
    ('mechanical engineer', 'mechanical engineering'),
    ('electrical engineer', 'electrical engineering'),
    ('civil engineer', 'civil engineering', 'structural engineer'),
    ('manufacturing engineer', 'industrial engineer'),
    ('hardware engineer', 'hardware engineering'),
    ('network engineer', 'network engineering'),
    ('security engineer', 'cybersecurity engineer'),
    ('site reliability engineer', 'SRE', 'DevOps engineer', 'DevOps'),
    ('quality assurance', 'QA engineer', 'software tester', 'test automation engineer'),
    ('machine learning engineer', 'ML engineer', 'MLE', 'AI engineer'),
    ('data engineer', 'data engineering', 'analytics engineer'),
    ('data entry', 'data entry analyst', 'data entry clerk'),
    ('data scientist', 'data science'),
    ('data analyst', 'data analytics', 'business intelligence analyst', 'BI analyst', 'reporting analyst'),
    ('business analyst', 'business analysis'),
    ('financial analyst', 'finance analyst', 'FP&A analyst'),
    ('nursing', 'nurse'),
    ('registered nurse', 'RN', 'staff nurse', 'registered nursing'),
    ('practical nurse', 'licensed practical nurse', 'licensed vocational nurse', 'LPN', 'LVN'),
    ('nursing assistant', 'nurse assistant', 'nurse aide', 'nursing aide', 'CNA', 'patient care technician'),
    ('medical assistant',), ('medical receptionist',),
    ('pharmacy technician',), ('pharmacist',),
    ('physician assistant', 'physician associate'),
    ('dental hygienist', 'registered dental hygienist', 'RDH'),
    ('nurse practitioner', 'advanced practice nurse'),
    ('physical therapist', 'physiotherapist'),
    ('teacher', 'school instructor'),
    ('electrician',), ('plumber',), ('truck driver', 'CDL driver'),
)

_GENERIC = set('manager management lead head director specialist associate analyst engineer '
               'engineering developer designer consultant coordinator officer assistant executive '
               'representative supervisor technician operations partner staff team pm'.split())
_IGNORE = set('a an the of for in and senior sr junior jr principal ii iii iv remote'.split())


def _words(text: str) -> frozenset[str]:
    text = re.sub(r'\b(front|back|full)[\s-]+(end|stack)\b', r'\1\2', text.casefold())
    text = re.sub(r'\br\.n\b', 'rn', text)
    text = re.sub(r'\bnon[ -]clinical\b', 'nonclinical', text)
    text = re.sub(r'\bdev[ -]ops\b', 'devops', text)
    text = re.sub(r'\bops\b', 'operations', text)
    text = re.sub(r'\beng(?:r)?\b', 'engineer', text)
    text = re.sub(r'\bmgr\b', 'manager', text)
    text = re.sub(r'\bmgmt\b', 'management', text)
    text = re.sub(r'\bdev\b', 'developer', text)
    return frozenset(re.findall(r'[^\W_]+[+#]*', text)) - _IGNORE


_PATTERNS = tuple((group[0], _words(alias)) for group in _ROLES for alias in group)
_SALES = {'sales', 'sales executive', 'sales development', 'sales leadership', 'business development',
          'product sales'}
_OPERATIONS = {'sales operations', 'product operations', 'manufacturing operations', 'business operations',
               'warehouse operations', 'logistics', 'IT operations', 'marketing operations'}
_FAMILIES = {
    'sales': _SALES - {'sales'},
    'operations': _OPERATIONS,
    'nursing': {'registered nurse', 'practical nurse', 'nurse practitioner'},
    'engineering': {name for name, _ in _PATTERNS if 'engineer' in name} - {'engineering'},
    'technology': {'technical support', 'systems administrator', 'software engineer', 'IT operations',
                   'network engineer', 'security engineer', 'site reliability engineer',
                   'data engineer', 'machine learning engineer', 'engineering manager',
                   'quality assurance', 'data analyst', 'data scientist'},
}
_RELATED = (
    {'program manager', 'project manager', 'implementation manager'},
    {'campaign manager', 'product marketing', 'marketing manager'},
    {'people manager', 'engineering manager', 'human resources'},
    _SALES | {'account manager', 'customer success'},
    {'sales operations', 'CRM administration'},
    {'warehouse operations', 'logistics', 'manufacturing operations'},
    {'customer success', 'customer support', 'implementation manager'},
    {'software engineer', 'site reliability engineer', 'machine learning engineer', 'quality assurance',
     'data engineer', 'security engineer', 'engineering manager'},
    {'data scientist', 'data analyst', 'machine learning engineer', 'business analyst'},
    {'registered nurse', 'nurse practitioner'},
    {'product designer', 'graphic designer'},
)

# Require actions, since titles in descriptions often name collaborators.
_DUTIES = {
    'product manager': r'(?:own|define|drive|manage) (?:the )?product (?:roadmap|strategy|backlog)',
    'project manager': r'(?:manage|track|coordinate) (?:the )?project (?:timelines|budgets|schedules)',
    'campaign manager': r'(?:run|manage|launch|optimize) (?:paid |marketing |email |ad )?campaigns',
    'people manager': (r'(?:manage|supervise|coach|lead) (?:a team of \w+|(?:a |the |our )?sales team'
                       r'|(?!no |zero |0 )\w+ direct reports)'),
    'software engineer': r'(?:write|develop|build|maintain) (?:production |backend )?(?:code|software|apis)',
    'sales executive': (r'close (?:new )?(?:business|deals|contracts)|sell (?:medical devices|software)'
                        r'|(?:carry|own) (?:an? )?(?:personal|individual|sales) quota'),
    'sales leadership': (r'(?:lead|manage|supervise|coach|build) (?:our |the |a )?'
                         r'(?:team of (?:\w+ )?(?:sales reps?|sellers|account executives?|'
                         r'sales representatives?)|sales team)'),
    'sales enablement': r'(?:deliver sales training|train (?:the )?sales (?:team|representatives|reps))',
    'account manager': r'(?:handle|manage|own) (?:account |customer )?renewals',
    'customer success': r'(?:manage|own|lead) (?:customer |client )?onboarding',
    'sales operations': (r'(?:build|prepare|produce|manage|own) (?:the )?'
                         r'(?:sales forecasts?|territory plans?|sales dashboards?|sales operations)'),
    'individual contributor': r'individual[- ]contributor (?:role|position)|no direct reports',
    'CRM administration': r'(?:administer|maintain) (?:the )?(?:crm|salesforce)',
    'operations': r'(?:manage|run|oversee|direct) (?:daily|day[- ]to[- ]day|multi[- ]site|business) operations',
    'office assistant': r'(?:schedule meetings|manage calendars|perform clerical duties)',
    'data entry': r'(?:perform data entry|enter data into|key in orders)',
    'registered nurse': r'(?:active |current )?(?:rn|registered nurse) licen[cs]e (?:is )?required',
    'nurse practitioner': r'(?:np|aprn|nurse practitioner) licen[cs]e (?:is )?required',
    'direct care': (r'(?:provide|deliver|perform) (?:direct patient|bedside|hands[- ]on patient) care'
                    r'|administer medications|assess patients'),
    'nonclinical': (r'no (?:direct )?patient (?:care|contact)|non[- ]?clinical (?:role|position)'
                    r'|(?:review|audit|process) insurance claims|assign billing codes'),
    'recruiter': r'(?:source|screen|recruit) (?:qualified )?candidates',
    'accountant': r'(?:reconcile accounts|prepare financial statements|maintain the general ledger)',
    'data analyst': r'(?:build|create|develop) (?:sql |(?:power )?bi |tableau )?dashboards',
    'business analyst': r'(?:gather|document|elicit) business requirements',
    'data scientist': r'(?:train|develop|build|fit) (?:predictive|machine learning|ml|statistical) models',
    'data engineer': r'(?:build|maintain|design) (?:etl pipelines|data pipelines|data warehouses)',
    'frontend development': r'(?:build|develop) (?:frontend|front-end) (?:applications|interfaces)',
}

# Keep references to work done by collaborators out of the responsibility signals.
_INDIRECT = re.compile(
    r"\b(?:(?:help|enable|support|assist|empower) (?:\w+ ){1,4}|"
    r"(?:teams?|staff|colleagues|partners|stakeholders|sellers|engineers) (?:who|that|which) (?:\w+ ){0,2}|"
    r"(?:not|never|occasionally|sometimes|\w+n't) (?:\w+ ){0,2})$"
)
_ACTIONS = {name: re.compile(rf'\b(?:{pattern})\b') for name, pattern in _DUTIES.items()}

_DIGITAL = set('software digital saas app mobile web cloud'.split())
_PHYSICAL = set('physical hardware apparel furniture packaging footwear cpg'.split())
_SPECIALTIES = set('frontend backend fullstack mobile ios android'.split())


@dataclass(frozen=True)
class _Role:
    words: frozenset[str]
    functions: frozenset[str]


@lru_cache(maxsize=4096)
def _role(text: str) -> _Role:
    text = re.split(r'\b(?:reporting to|(?<=assistant )(?:to|for))\b', text, flags=re.I)[0]
    words = _words(text)
    hits = [(name, phrase) for name, phrase in _PATTERNS if phrase <= words]
    # "Sales operations" contains "sales". Keep only the specific occupation.
    functions = frozenset(name for name, phrase in hits if not any(phrase < p for _, p in hits))
    if functions == {'engineering'} and words - {'engineering', 'engineer'}:
        # A discipline outside the dictionary may be a specialty of any engineer.
        functions = frozenset()
    if 'recruiter' in functions:
        functions = frozenset({'recruiter'})
    elif 'office assistant' in functions:
        functions = frozenset({'office assistant'})
    elif functions & {'sales operations', 'sales enablement', 'sales engineer'}:
        functions -= _SALES | {'operations', 'people manager'}
    elif len(functions) > 1:
        specific = functions - _FAMILIES.keys()
        functions = specific or functions
    if 'sales leadership' in functions:
        functions -= {'people manager'}
    return _Role(words, functions)


def role_variants(targets: list[str]) -> list[str]:
    """Return stable, case-insensitively unique queries, originals first."""
    functions: set[str] = set()
    for target in targets:
        role = _role(target)
        functions.update(role.functions)
        if 'sales' in role.functions and not role.words & {'director', 'manager'}:
            functions.update({'sales executive', 'sales development'})
            if not _individual(role):
                functions.add('sales leadership')
    aliases = [alias for group in _ROLES if group[0] in functions for alias in group]
    queries: dict[str, str] = {}
    for query in [*targets, *aliases]:
        if query.strip():
            queries.setdefault(query.strip().casefold(), query.strip())
    return list(queries.values())


def _individual(role: _Role) -> bool:
    return 'ic' in role.words or {'individual', 'contributor'} <= role.words


def _sales_scope(job: _Role, target: _Role, duties: set[str]) -> tuple[bool | None, str] | None:
    """Only explicit scope requests constrain whether the seller leads a team."""
    team = 'sales leadership' in target.functions
    individual = _individual(target)
    if team == individual:
        return None
    leads = 'sales leadership' in job.functions or bool({'people manager', 'sales leadership'} & duties)
    solo = 'individual contributor' in duties or _individual(job)
    if leads and solo:
        return None, 'Mixed sales responsibilities'
    if leads:
        return team, 'Sales team leadership'
    if solo or job.words & {'ae', 'sdr', 'bdr', 'rep', 'representative'} or {'account', 'executive'} <= job.words:
        return individual, 'Individual sales role'
    return None, 'Sales team scope unclear'


def _nursing_scope(job: _Role, target: _Role, duties: set[str]) -> tuple[bool | None, str] | None:
    # A license alone says nothing about patient contact.
    clinical = bool(target.words & {'clinical', 'bedside', 'staff'} or {'patient', 'care'} <= target.words)
    nonclinical = 'nonclinical' in target.words
    if clinical == nonclinical:
        return None
    care = 'direct care' in duties or bool(job.words & {'bedside', 'icu', 'nicu', 'pacu'})
    indirect = ('nonclinical' in duties or 'nonclinical' in job.words
                or {'utilization', 'review'} <= job.words or {'medical', 'coding'} <= job.words)
    if care == indirect:
        return None, 'Patient contact unclear'
    return clinical == care, 'Direct patient care' if care else 'Nonclinical work'


_DATA = {'data scientist', 'business analyst', 'data analyst', 'data engineer'}
_NURSES = {'registered nurse', 'nursing'}


def _function_scope(job: _Role, target: _Role, duties: set[str]) -> tuple[bool | None, str] | None:
    """Resolve specific work before a broad title or related field can mask it."""
    actual, wanted = job.functions, target.functions
    if 'sales' in job.words and actual & _NURSES and 'sales executive' in duties:
        if 'direct care' in duties:
            return None, 'Mixed sales and nursing work'
        if wanted & _NURSES or wanted & {'sales', 'sales executive'}:
            return bool(wanted & _SALES), 'Sales role using nursing expertise'
    if wanted & _NURSES:
        if 'nurse practitioner' in actual & duties and 'registered nurse' in wanted - duties:
            return False, 'Practitioner license required'
        if actual & _NURSES or 'registered nurse' in duties:
            return _nursing_scope(job, target, duties)

    if wanted & _SALES and not duties & _SALES:
        if actual & {'customer success', 'account manager'} & duties:
            return False, 'Existing customer service or retention'
        if 'sales enablement' in duties and not actual:
            return False, 'Sales training duties'
    if 'sales leadership' in wanted and not actual:
        if 'sales leadership' in duties:
            return _sales_scope(job, target, duties)
        if {'sales executive', 'individual contributor'} <= duties:
            return False, 'Individual sales role'

    if 'operations' in wanted and actual & (_OPERATIONS | {'operations'}):
        if 'operations' in duties:
            return True, 'Runs daily operations'
        if target.words & {'director', 'head', 'manager', 'management', 'leadership'}:
            if 'data entry' in duties or (
                job.words & {'assistant', 'analyst', 'coordinator'}
                and duties & {'office assistant', 'data analyst', 'sales operations'}
            ):
                return False, 'Operations support duties'
            if job.words & {'assistant', 'analyst', 'coordinator', 'lead'}:
                return None, 'Operations responsibility unclear'
    if 'business operations' in wanted and 'operations' in actual:
        if {'sales operations', 'CRM administration'} <= duties and 'operations' not in duties:
            return False, 'Sales operations duties'

    if 'product manager' in wanted and not actual and 'product manager' not in duties:
        other = duties & {'project manager', 'operations', 'campaign manager'}
        if other:
            return False, f'Duties indicate {min(other)}'

    if wanted & _DATA and not actual & wanted and not duties & wanted:
        other = duties & _DATA
        if len(other) == 1 and (other & actual or not actual and 'analyst' in job.words):
            return False, f'Duties indicate {min(other)}'
        if 'data engineer' in wanted and 'software engineer' in actual and 'frontend development' in duties:
            return False, 'Frontend application development'
    if 'software engineer' in wanted and 'data engineer' in actual & duties and not duties & wanted:
        return False, 'Data pipeline engineering'
    return None


def _compare(job: _Role, target: _Role, duties: set[str], domains: set[str]) -> tuple[bool | None, str]:
    actual, wanted = job.functions, target.functions
    scope = _function_scope(job, target, duties)
    if scope is not None:
        return scope
    if actual & _SALES and {'sales operations', 'CRM administration'} <= duties:
        if 'sales executive' in duties:
            return None, 'Mixed selling and sales operations'
        if wanted & _SALES or 'sales operations' in wanted:
            return 'sales operations' in wanted, 'Duties indicate sales operations'
    if actual & _SALES and wanted & _SALES:
        scope = _sales_scope(job, target, duties)
        if scope is not None:
            return scope
        if actual | wanted == {'sales executive', 'sales development'}:
            return False, 'Prospecting and closing roles differ'
    if actual == {'registered nurse', 'practical nurse'} and actual & wanted:
        return True, f'Title accepts {min(actual & wanted)}'
    if 'operations' in wanted and 'operations' in job.words and actual == {'human resources'}:
        return None, 'People operations specialty'
    if any(_FAMILIES[a] & _FAMILIES[w] for a in actual & _FAMILIES.keys()
           for w in wanted & _FAMILIES.keys() if a != w):
        return None, 'Overlapping occupational fields'
    for family, specialties in _FAMILIES.items():
        if family in wanted and actual & specialties:
            return True, f'Title matches {family}'
        if family in actual and wanted & specialties:
            if duties & wanted:
                return True, f'Duties indicate {min(duties & wanted)}'
            return None, f'{family.capitalize()} specialty unclear'
    common = actual & wanted
    if common == {'engineering'}:
        return None, 'Engineering discipline unclear'
    if common & {'product manager', 'product designer'}:
        digital, physical = bool(domains & _DIGITAL), bool(domains & _PHYSICAL)
        if (digital == physical and target.words & (_DIGITAL | _PHYSICAL)) or (
            target.words & _DIGITAL and target.words & _PHYSICAL
        ):
            return None, 'Product type unclear'
        if (digital and target.words & _PHYSICAL) or (physical and target.words & _DIGITAL):
            return False, 'Different product type'
    if common:
        if 'software engineer' in common and (target.words & _SPECIALTIES) - job.words:
            return None, 'Software specialty unclear'
        if len(actual) > 1 or len(wanted) > 1:
            return None, 'Mixed title functions'
        return True, f'Title matches {min(common)}'
    if actual and wanted:
        if actual == {'recruiter'}:
            return False, 'Recruiting role'
        if duties & wanted or any(actual & group and wanted & group for group in _RELATED):
            return None, 'Related or mixed responsibilities'
        return False, f'Title indicates {min(actual)}'
    if not actual:
        functions = duties - {'individual contributor', 'CRM administration', 'direct care', 'nonclinical'}
        expanded = wanted.union(*(_FAMILIES.get(name, set()) for name in wanted))
        if len(functions) > 1 or 'CRM administration' in duties and functions & _SALES:
            return None, 'Mixed responsibilities'
        if functions & expanded:
            return True, f'Duties indicate {min(functions & expanded)}'
        if ('sales operations' in functions and wanted & _SALES
                or 'sales executive' in functions and 'sales operations' in wanted):
            return False, f'Duties indicate {min(functions)}'
    if target.words - _GENERIC and target.words <= job.words:
        if actual == {'recruiter'}:
            return False, 'Recruiting role'
        return True, 'Target terms in title'
    return None, 'Function unclear'


def role_match(title: str, description: str, targets: list[str]) -> tuple[bool | None, str]:
    """Any match wins. Reject only when every supplied target conflicts."""
    job = _role(title)
    body = ' '.join(description.casefold().split())
    duties = {
        name for name, action in _ACTIONS.items()
        if body and any(not _INDIRECT.search(body, max(0, m.start() - 80), m.start())
                        for m in action.finditer(body))
    }
    domains = set(job.words)
    if 'product manager' in job.functions or 'product designer' in job.functions:
        domains.update(re.findall(
            r'\b(software|digital|saas|physical|hardware) products?\b'
            r'(?! (?:manag\w*|owner\w*|lead\w*|design\w*|team\w*)\b)', body
        ))
    result = None
    for target in targets:
        if not target.strip():
            continue
        decision = _compare(job, _role(target), duties, domains)
        if decision[0] is True:
            return decision
        if decision[0] is None or result is None:
            result = decision
    return result or (None, 'No target roles')


def role_candidate(title: str, targets: list[str]) -> bool:
    """Keep uncertain titles until responsibilities are available."""
    return role_match(title, '', targets)[0] is not False

"""Resolve a proposed family to an independently checked assertion and scope."""
import re
from functools import lru_cache

from .ats_locations import label_country
from .profile_projection import country_name
from .semantic_index import neighbors

# A similarity score never overrides a change of subject or a compound control.
OTHER_SUBJECT = re.compile(
    r"\b(?:reference|referr?er|referral|someone else|another person|spouse|partner|dependent|"
    r"relative|colleague|coworker|friend|counsel|contact person|parent|child|emergency|supervisor|manager's|previous employer's|recruiter|guardian)\b"
)
CONDITIONAL = re.compile(
    r"\b(?:not|no longer|never|unless|except|if|above|below|other than|instead|excluding|"
    r"without|don't|doesn't|aren't|won't|didn't|can't|cannot|unable|ineligible|unwilling)\b|[?;!]"
)
RESIDENCE = {
    'identity.city': {'city', 'town', 'municipality', 'locality'},
    'identity.country': {'country', 'nation'},
    'identity.state': {'state', 'province'},
    'identity.postal_code': {'zip', 'zipcode', 'postcode', 'postal'},
}
NAMES = {
    'identity.first_name': {'first', 'given', 'forename'},
    'identity.last_name': {'last', 'family', 'surname'},
    'identity.legal_name': {'legal', 'passport', 'official', 'government','id','officially','identification'},
    'identity.preferred_name': {'preferred', 'prefer', 'nickname', 'called', 'call', 'addressed', 'refer', 'address', 'go'},
}


# Bind only recognized attributes. A word that could change who, where, when or
# what is being requested must not disappear just because the vector is close.
_REQUEST = frozenset("""
    what which where who whom how do you are your yours is the a an us we should would could can may
    i my as it for in on of at with to by that this from here enter fill list provide tell share
    please kindly give write type select specify supply indicate choose state confirm put down
    applicant candidate personal information details need let know want like use answer question
    application form field records exactly just below only appear appears appearing shown printed
    recorded reflected listed written displayed used normally typically generally usually commonly
    right now then these days today currently current present presently time moment point be being does
""".split())
_ADDRESS = frozenset("""
    residential residence reside residing resides live living lives based base located situated
    location stay staying home address primary main out physical physically call consider city locality town corresponds corresponding name
    municipality state province nation country postal zip zipcode code postcode or
""".split())
_PERSON = frozenset("""
    first given last family surname forename full complete legal official legally name names
    identification document documents documentation passport government issued government-issued according per id card photo birth certificate
    pronounced pronounce pronunciation phonetic phonetically spelling spell prefer preferred nickname
    called call address refer known go wished wish correspondence communication communications
    during process interview addressed communications conversations work and
    contact contacting when speaking communicate our team written introductions
""".split())
_EMPLOYMENT = frozenset("""
    employer employed employ employs employing employment organization organisation company firm
    business work working position occupation job role professional title designation hold holding
    held occupied occupy serve serving official name workplace place
""".split())


def _personal(q, terms, candidates, hint):
    if re.search(r"\w+'s\b|[/&+]", q):
        return None
    payload = terms - _REQUEST
    if (payload <= _PERSON and terms & {'name','surname','forename','nickname','called','call','refer','address','addressed','go'}):
        if 'identity.preferred_name' in candidates and terms & {'communication','communications','correspondence','contacting','introductions'} and not terms & {'legal','official','first','last','family'}:
            return 'identity.preferred_name'
        if terms & {'phonetic','pronunciation','pronounce','pronounced','phonetically'}:
            return 'identity.name_pronunciation' if 'identity.name_pronunciation' in candidates else None
        choices = {k for k,v in NAMES.items() if v & terms}
        if (not choices and 'identity.preferred_name' in candidates and 'name' in terms
                and 'known' in terms and 'by' in terms and terms & {'wish','want','like'}):
            return 'identity.preferred_name'
        if (not choices and hint == 'identity.preferred_name' and 'name' in terms
                and terms & {'wish','want','like'} and terms & {'use','used'}
                and not terms & {'first','last','given','official','full','complete'}):
            return hint
        if 'identity.preferred_name' in choices and len(choices) > 1:
            return None
        if len(choices) > 1 and 'identity.legal_name' in choices:
            if {'first', 'last'} <= terms:
                return 'identity.legal_name' if 'identity.legal_name' in candidates else None
            choices.remove('identity.legal_name')
        if len(choices) == 1:
            name = choices.pop()
            return name if name in candidates else None
    if terms & {'prefer','preferred','want','would','should','like','from'}:
        return None
    if payload <= _ADDRESS:
        places = {key for key, nouns in RESIDENCE.items() if nouns & terms}
        if len(places) > 1 and q.startswith('state '):
            places.discard('identity.state')
        if len(places) != 1:
            return None
        place = places.pop()
        if 'code' in terms and place != 'identity.postal_code':
            return None
        return place if place in candidates else None
    if not payload <= _EMPLOYMENT:
        return None
    if re.search(r'\b(?:at (?:this|the present) time|at the moment)\b', q):
        terms = terms | {'now'}
    if terms & {'title','role','position','designation','occupation'}:
        if terms & {'current','currently','present','presently','now','today','moment','hold','occupy'}:
            return 'employment.current_title' if 'employment.current_title' in candidates else None
    if ('employment.current_company' in candidates and
            (terms & {'employs','employing'} or terms & {'who','whom','where'} and terms & {'work','working','employed'}
             or terms & {'current','currently','present','presently','now','today','moment'}
             and terms & {'employer','organization','organisation','company','business','firm'})):
        return 'employment.current_company'


def _legal(q, terms, country, candidates):
    if not country or terms & {'oriented','unrestricted','restrictions','restriction','limited','only',
            'permanent','citizenship','citizen','visa-holder','export','subsidiary','subsidiaries',
            'affiliates','residence','reside','resident','eligible-to-relocate','unlimited','employers'}:
        return None
    if re.search(r'\b(?:full|part)[ -]time|for (?:any|our|this|a specific) employer|[&/;]|\d', q):
        return None
    if terms & {'expired','until','must','renew','maintain','history','ever','previously','pending',
                'form','proof','permanently','restricted','specific','certain','unconditionally','limit',
                'national','contract','support','citizenship','sponsored-by'}:
        return None
    if re.search(r'\byou (?:need to |have to |will |would )?sponsor\b', q):
        return None
    if 'clearance' in terms:
        if re.search(r'\b(?:have to|need to|expected to|required to)\b', q):
            return None
        if terms - _REQUEST - set('security clearance still eligible qualify obtain receive acquire get secure valid active possession possess hold holder holding have to for able granted obtaining under eligibility a'.split()):
            return None
        if 'security' not in terms or terms & {'prior','past','ever','previous','level','type','secret',
                                               'government','federal','public','trust','cjis','expired'}:
            return None
        if terms & {'obtain','receive','acquire','get','secure','eligible','qualify'}:
            family = 'eligibility.clearance_eligible'
        elif terms & {'active','current','valid','currently','possess','hold','holder','holding'}:
            family = 'eligibility.clearance_held'
        else:
            return None
        if family in candidates:
            return family, country
        return None
    region = country_name(country).casefold()
    if not region or label_country(country).casefold() != region:
        return None
    # A separately named jurisdiction, even in an example, prevents transfer.
    aliases = {'united states': r'united states(?: of america)?|u\.?s\.?(?:a\.?)?',
               'united kingdom': r'united kingdom|u\.?k\.?'}
    rest, count = re.subn(r'(?<!\w)(?:' + aliases.get(region, re.escape(region)) + r')(?!\w)', '', q)
    if count != 1 or re.search(r'\b(?:and|abroad|elsewhere|company|another|different|relocate|restric\w*|limitat\w*)\b', rest):
        return None
    if re.search(r'\b(?:in|within|for|at|to) (?!the\b|a\b|this\b|an\b|work\b|employment\b|'
                 r'present\b|future\b|any\b|your\b|be\b|accept\b|take\b|legally\b|obtain\b|maintain\b)\w+', rest):
        return None
    if terms & {'sponsor','sponsorship','sponsored','sponsoring'}:
        family = 'eligibility.sponsorship'
        now = bool(terms & {'now','currently','presently','today','current','present','immediately'})
        later = bool(terms & {'future','later','eventually','someday'})
        if (family not in candidates or not (now or later) or (now and later) != ('or' in terms)
                or not terms & {'need','requires','require','required','needed','needing','necessary'}):
            return None
        return family, region, 'both' if now and later else 'future' if later else 'now'
    family = 'eligibility.work_authorized'
    if terms & {'full','future','later','or','permit','proof','documentation','verify','visa','require','supply','provide'}:
        return None
    if terms & {'employer','sponsored','sponsoring','sponsor','sponsorship','future','prospective','will'}:
        return None
    if (family in candidates and terms & {'employment','work','working','employed'} and
            terms & {'authorized','authorised','authorization','authorisation','entitled','permitted',
                     'lawfully','legally','allowed','right','permission'}):
        return family, region, 'now'


@lru_cache(maxsize=4096)
def semantic_frame(q, company, country, kind, hint=''):
    """The caller has already checked field type, sections, disclosure and posting policy."""
    if not q or len(q) > 260 or CONDITIONAL.search(q) or OTHER_SUBJECT.search(q):
        return None
    terms = set(re.findall(r"[a-z0-9-]+", q))
    if terms & {'and','or'} and not terms & {'sponsorship','visa','travel','zip','postal','first','last'} and not (
            'or' in terms and sum(len(nouns & terms) > 1 for nouns in RESIDENCE.values()) == 1):
        return None
    query = q
    if company and re.search(r'\b(?:employed|employment|employee|staff|payroll|worked|employer)\b', q):
        query = re.sub(r'(?<!\w)' + re.escape(company) + r'(?!\w)', 'our company', q)
    ranked = neighbors(query)
    if not ranked:
        return None
    candidates = {name for name, score in ranked[:3] if score >= max(.42, ranked[0][1] - .16)}
    if hint:
        candidates = {hint}
    if terms & {'authorized','authorised','sponsor','sponsorship','clearance','employment','work','working','employed'}:
        if legal := _legal(q, terms, country, candidates):
            return legal
    if (kind in ('text','textarea','single_select') and 'sensitive.personal' != ranked[0][0] and
            not re.match(r'^(?:is|are|can|have|do|did|will) (?:you|your)\b', q)):
        if key := _personal(q, terms, candidates, hint):
            return (key,)
    if company and 'employment.previous' in candidates and not re.search(
            r'\b(?:hired|directly|indirectly|contract|intern|subsidiary|affiliate|parent|agencies|partner|'
            r'consulting|part-time|full-time|temporary|permanent|freelance|another|other|division|branch)\b', query):
        if ((terms & {'ever','previously','before','former','past','prior','formerly','once'} or 'at any time' in q or 'at any point' in q)
                and terms & {'employment','employee','employed','payroll','staff','worked','employer'}
                and not terms & {'contractor','consultant','vendor','agency','affiliates','subsidiaries','client',
                                 'currently','current','application','interviewed','through','since','with'}
                and ('our company' in query or ' here' in query or query.endswith(' us'))
                and not re.search(r'\d', query)):
            return ('employment.previous',)
    return None


# Entity boundaries are separate from meaning. In particular, tokenization by
# MiniLM alone loses the difference between C, C++ and C# in many contexts.
@lru_cache(maxsize=1)
def _tool_pattern():
    from .tailoring_keywords import TOOLS, SKILL_NAMES

    names = {t.casefold() for t in TOOLS} | set(SKILL_NAMES) | {
        'c', 'r', 'ruby', 'php', 'sentry', 'kotlin', 'scala', 'swift', 'node.js', 'golang',
        'gcp', 'azure', 'linux', 'mysql', 'redis', 'kafka', 'databricks', 'salesforce', 'sap'}
    alternatives = '|'.join(map(re.escape, sorted(names, key=lambda s: (-len(s), s))))
    return re.compile(r'(?<![\w+#.])(?:' + alternatives + r')(?![\w+#.])')


_PRACTICE = frozenset("""
    experience experiences experienced background hands-on used use using worked work working
    utilize utilized utilizing utilising utilised applied practice practiced done usage utilised practiced practising
""".split())
_PROFESSIONAL = frozenset("""
    professional professionally workplace employment employed career occupations job jobs
    positions roles duties role worksite position
""".split())
_DURATION = frozenset("""
    year years yrs count counting long how much many length measured involvement sum total
    number duration spent time cumulative combined altogether overall roughly approximately
    estimate nearest expressed accumulated quantify amount
""".split())
_FRAME = _REQUEST | _PRACTICE | _PROFESSIONAL | _DURATION | frozenset("""
    has have did had been any ever before earlier previously prior past during through throughout
    part something occasion involving included include includes involved firsthand first-hand
    personally yourself practical real direct actual hands on directly individually put into
    tool technology software language skill skills capacity setting settings across gained
    environment environments context contexts answer whether toolkit day-to-day basis
    task tasks made make making carried out doing brought project projects
    actually practically real-world applying
    point specifically history already
    toolset technologies tools including actively opportunity chance work-related
    previous occasions
    built building delivered completed performed involve acquired
    regularly situations codebase coding
""".split())
_WORD = re.compile(r'\.?[\w+#-]+(?:\.[\w+#-]+)*')


@lru_cache(maxsize=2048)
def skill_frame(q, kind, hint=''):
    """Compare predicates with a common placeholder, then restore the exact tool."""
    from .tailoring_keywords import SKILL_NAMES

    if (len(q) > 180 or CONDITIONAL.search(q) or OTHER_SUBJECT.search(q)
            or re.search(r"\b(?:authori[sz]\w*|lawfully|legally|eligible|entitled|sponsor\w*|visa|clearance|permit)\b", q)):
        return None
    # Bare "work" can be a right, obligation or preference. Require a
    # practice predicate before interpreting a free-form object as a tool.
    if not (_PRACTICE - {"work"} | {"years", "yrs"}).intersection(_WORD.findall(q)) and not re.search(
            r"\b(?:done|did|occasion to|chance to|opportunity to) (?:any )?work (?:with|using)\b", q):
        return None
    # Reduce framing phrases before locating the object. A modifier outside
    # one of these phrases (notably "production") stays part of the assertion.
    q = re.sub(r"\b(?:direct|hands-on|practical|first-hand) exposure to\b", "experience with", q)
    q = re.sub(r"\btechnical (experience|background|toolkit)\b", r"\1", q)
    q = re.sub(r"\b(?:at some point|at any point|at any time) in (?:your|the) past\b", "before", q)
    q = re.sub(r"\b(?:as a part of|as part of)\b", "in", q)
    found = list(_tool_pattern().finditer(q))
    # A dictionary hit may identify only the head of a product name.
    # Mask the entire contiguous noun phrase for embedding, retaining its
    # exact spelling in the key. Never bridge a conjunction or a second tool.
    if len(found) > 1:
        return None
    spans = [m.span() for m in found]
    for token in _WORD.finditer(q):
        if token[0] not in _FRAME and not any(a <= token.start() < b for a, b in spans):
            spans.append(token.span())
    spans.sort()
    if not 1 <= len(spans) <= 4:
        return None
    if any(q[left[1]:right[0]] != ' ' for left, right in zip(spans, spans[1:])):
        return None
    start, end = spans[0][0], spans[-1][1]
    subject = q[start:end]
    if re.search(r'\b(?:and|or|not|but|nor|plus)\b', subject):
        return None
    rest = q[:start] + ' ' + q[end:]
    terms = set(_WORD.findall(rest))
    if (not re.search('[a-z]', subject) or re.search(r'[\d+&/;:#]', rest) or terms - _FRAME
            or terms & {'would','should','want','like','current','currently','presently','today','now',
                        'prefer','can','could','may','typically','usually','only','normally'}):
        return None
    years = bool(terms & {'year','years','yrs'})
    qualifiers = {}
    contexts = {
        'project': {'project', 'projects'}, 'task': {'task', 'tasks'}, 'daily': {'day-to-day'},
        'regular': {'regularly'}, 'coding': {'coding', 'codebase'},
        'building': {'built','building'}, 'delivery': {'delivered','completed'},
    }
    for context, words in contexts.items():
        if terms & words:
            qualifiers[context] = 'required'
    if years and kind in ('boolean','single_select'):
        return None
    if not years and (kind not in ('boolean','single_select') or terms & (_DURATION - {'time'})):
        return None
    if not years and 'time' in terms and 'at any time' not in q:
        return None
    masked = q[:start] + 'python' + q[end:]
    family = 'experience.skill_duration' if years else 'experience.skill'
    if hint != family and dict(neighbors(masked)[:2]).get(family, 0.) < .50:
        return None
    professional = bool(terms & _PROFESSIONAL or re.search(
        r'\b(?:at work|work experience|in your work|for work|as part of your work|work-related|in a work setting)\b', rest))
    slots = {'skill': SKILL_NAMES.get(subject, subject), **qualifiers}
    if years:
        slots.update(unit='years', context='professional' if professional else 'general')
    elif professional:
        slots['context'] = 'professional'
    return family, slots

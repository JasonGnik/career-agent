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
    'identity.preferred_name': {'preferred', 'prefer', 'nickname', 'called', 'call', 'refer', 'address', 'go'},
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
    right now then these days today currently current present presently time moment point
""".split())
_ADDRESS = frozenset("""
    residential residence reside residing resides live living lives based base located situated
    location stay staying home address primary out physical call consider city locality town
    municipality state province nation country postal zip zipcode code postcode or
""".split())
_PERSON = frozenset("""
    first given last family surname forename full complete legal official legally name names
    identification document documents passport government issued id card photo birth certificate
    pronounced pronounce pronunciation phonetic phonetically spelling spell prefer preferred nickname
    called call address refer known go wished wish correspondence communication communications
    during process interview and
""".split())
_EMPLOYMENT = frozenset("""
    employer employed employ employs employing employment organization organisation company firm
    business work working position occupation job role professional title designation hold holding
    held occupied occupy serve serving official name workplace place
""".split())


def _personal(q, terms, candidates):
    if re.search(r"\\w+'s\\b|[/&+]", q):
        return None
    payload = terms - _REQUEST
    if (payload <= _PERSON and terms & {'name','surname','forename','nickname','called','call','refer','address','go'}):
        if terms & {'phonetic','pronunciation','pronounce','pronounced','phonetically'}:
            return 'identity.name_pronunciation' if 'identity.name_pronunciation' in candidates else None
        choices = {k for k,v in NAMES.items() if v & terms}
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
    if terms & {'title','role','position','designation','occupation'}:
        if terms & {'current','currently','present','presently','now','today','moment','hold','occupy'}:
            return 'employment.current_title' if 'employment.current_title' in candidates else None
    if ('employment.current_company' in candidates and
            (terms & {'employs','employing'} or terms & {'who','whom'} and terms & {'work','working','employed'}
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
    if 'clearance' in terms:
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
def semantic_frame(q, company, country, kind):
    """The caller has already checked field type, sections, disclosure and posting policy."""
    if not q or len(q) > 260 or CONDITIONAL.search(q) or OTHER_SUBJECT.search(q):
        return None
    terms = set(re.findall(r"[a-z0-9-]+", q))
    if terms & {'and','or'} and not terms & {'sponsorship','visa','travel','zip','postal','first','last'}:
        return None
    query = q
    if company and re.search(r'\b(?:employed|employment|employee|staff|payroll|worked)\b', q):
        query = re.sub(r'(?<!\w)' + re.escape(company) + r'(?!\w)', 'our company', q)
    ranked = neighbors(query)
    if not ranked:
        return None
    candidates = {name for name, score in ranked[:3] if score >= max(.42, ranked[0][1] - .16)}
    if terms & {'authorized','authorised','sponsor','sponsorship','clearance','employment','work','working','employed'}:
        if legal := _legal(q, terms, country, candidates):
            return legal
    if (kind in ('text','textarea','single_select') and 'sensitive.personal' != ranked[0][0] and
            not re.match(r'^(?:is|are|can|have|do|did|will) (?:you|your)\b', q)):
        if key := _personal(q, terms, candidates):
            return (key,)
    if company and 'employment.previous' in candidates:
        if ((terms & {'ever','previously','before','former','past','prior','formerly','once'} or 'at any time' in q)
                and terms & {'employment','employee','employed','payroll','staff','worked'}
                and not terms & {'contractor','consultant','vendor','agency','affiliates','subsidiaries','client',
                                 'currently','current','application','interviewed','through','since','with'}
                and ('our company' in query or ' here' in query or query.endswith(' us'))
                and not re.search(r'\d', query)):
            return ('employment.previous',)
    return None


# Words about the form of the question can be removed; the actual subject cannot.
_EXPERIENCE = frozenset("""
    what how many much total number of in the a an your you have has did is are do any can could please
    ever previously prior before previous personally yourself practical real direct actual hands-on hands
    on professional professionally job jobs work working worked experience experienced using used use
    utilization utilized utilizing utilise utilised done doing involve involved employed interacting interact interacted tried had gained spent time years year yrs count duration long would been with by as
    for during at career to this that tool technology software language background capacity setting
    skills skill set list enter indicate specify quantify provide share tell us state describe amount
    cumulative combined altogether overall roughly approximately estimate nearest measured expressed
    real-world firsthand first-hand put tooling worksite workplace role roles through across course
    practiced practice apply applied applying before past previously day-to-day duties environments
    environment context contexts tasks position positions part directly individually personal
    accumulated length involvement sum
    give report answer whether know

""".split())


def skill_frame(q, kind):
    """Mask the subject for embedding similarity, then bind it back to the exact slot."""
    if (len(q) > 180 or CONDITIONAL.search(q) or OTHER_SUBJECT.search(q)
            or re.search(r'[/&]|\b(?:at least|per year|more than|less than|production|management|'
                         r'manage\w*|lead\w*|team|certifi\w*|teach\w*|proficien\w*|familiar\w*|'
                         r'months?|recent\w*|since|over|minimum|under|paid|commercial|last|or|and)\b', q)):
        return None
    tokens = re.findall(r'\.?[\w+#-]+(?:\.[\w+#-]+)*', q)
    terms = set(tokens)
    if not terms & {'utilizing','utilised','interacted','tried','background','hands-on','experience','experienced','working','worked','used','using','use','applied','practice','utilized'}:
        return None
    years = bool(terms & {'yrs','year','years'})
    if years and (kind in ('single_select','boolean') or re.search(r'\d',q)):
        return None
    if not years and (kind not in ('single_select','boolean') or terms & {'how','describe','quantify','amount'}):
        return None
    names = [t for t in tokens if t not in _EXPERIENCE]
    if len(names) != 1 or not re.search('[a-z]', names[0]):
        return None
    subject = names[0]
    query = ' '.join('python' if token == subject else token for token in tokens)
    family = 'experience.skill_duration' if years else 'experience.skill'
    scores = dict(neighbors(query)[:2])
    if scores.get(family, 0.) < .58:
        return None
    professional = bool(terms & {'professional', 'professionally', 'workplace', 'jobs','job','career','roles','role'}
                        or re.search(r'\bat work\b|\b(?:employment|employed|duties|positions?|worksite|day-to-day)\b', q))
    slots = dict(skill=subject)
    if years:
        slots.update(unit='years', context='professional' if professional else 'general')
    elif professional:
        slots['context'] = 'professional'
    return family, slots


@lru_cache(maxsize=2048)
def tool_assertion(q, kind):
    """Identify the tool first, then ask the encoder about the surrounding predicate."""
    from .tailoring_keywords import TOOLS, SKILL_NAMES
    if (kind not in ('boolean', 'single_select', 'number', 'text') or len(q) > 180
            or CONDITIONAL.search(q) or OTHER_SUBJECT.search(q)):
        return None
    names = {t.casefold() for t in TOOLS} | set(SKILL_NAMES) | {
        'c', 'r', 'ruby', 'php', 'sentry', 'kotlin', 'scala', 'swift', 'node.js', 'golang',
        'gcp', 'azure', 'linux', 'mysql', 'redis', 'kafka', 'databricks', 'salesforce', 'sap'}
    found = list(re.finditer(r'(?<![\w+#.])(?:' + '|'.join(map(re.escape, sorted(names, key=lambda s:(-len(s),s)))) + r')(?![\w+#.])',q))
    if len(found) != 1:
        return None
    item = found[0]
    rest = q[:item.start()] + ' ' + q[item.end():]
    if re.search(r'[\d+&/;:#]',rest):
        return None
    terms = set(re.findall(r'[\w-]+',rest))
    if terms - _EXPERIENCE - _REQUEST - {'doing','done','used','put','toolkit','part','involving','included',
            'include','includes','involved','utilized','utilised','utilise','utilize','exercised','exercising',
            'previously','prior','past','earlier','tasks','task','projects','project','real-world','get','got',
            'chance','opportunity','worked','hands-on','day','counting','writing','written','wrote','code','coding'}:
        return None
    if terms & {'would','should','want','like','current','currently','presently','today','now','prefer','can','could'}:
        return None
    years = bool(terms & {'years','year','yrs'})
    if years and kind in ('boolean','single_select'):
        return None
    if not years and (kind not in ('boolean','single_select') or terms & {'how','much','many','describe'}):
        return None
    if not terms & {'experience','experienced','background','used','use','using','worked','working','utilized',
                    'utilised','utilizing','hands-on','applied','practice','involved','included','done'}:
        return None
    masked = q[:item.start()] + 'python' + q[item.end():]
    family = 'experience.skill_duration' if years else 'experience.skill'
    top, score = neighbors(masked)[0]
    if top != family or score < .5:
        return None
    professional = bool(terms & {'professional','professionally','career','workplace','job','jobs','role','roles',
                                 'position','positions','employed','duties','worksite'} or 'at work' in rest)
    slots = {'skill': SKILL_NAMES.get(item[0], item[0])}
    if years:
        slots.update(unit='years', context='professional' if professional else 'general')
    elif professional:
        slots['context'] = 'professional'
    return family, slots

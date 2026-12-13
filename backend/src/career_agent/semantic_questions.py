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


def _personal(q, terms, candidates):
    if re.search(r"\b(?:of|for) (?:your|the|a|an) (?:manager|lead|boss|teacher|team|client|agent|customer|applicant.s)\b|\w+'s\b", q):
        return None
    if terms & {'manager','boss','advisor','mentor','supervisor','instructor','teacher','client',
                'team','coworker','preferred-location','payroll','contract','region','abbreviation',
                'grew','growing','raised','originally','native','origin','assigned','family-member',
                'destination','headquarters','registered','remote','nearest','commute','email','phone',
                'number','website','salary','responsibilities','duties','industry','size','school','university',
                'unemployed','prospective','hiring','alternate','alternative','intended','other','second',
                'former', 'prior', 'past', 'previous', 'next', 'future', 'recent', 'latest',
                'born', 'citizen', 'citizenship', 'origin', 'nationality', 'visa', 'school'}:
        return None
    if 'birth' in terms and 'certificate' not in terms:
        return None
    if re.search(r'\b(?:relocat\w*|mov\w*|planning|intend|desired|target|office|interested|applying)\b', q):
        return None
    if (terms & {'name','surname','forename','nickname','called'} or 'call you' in q or 'address you' in q or 'refer to you' in q or 'call you' in q):
        if terms & {'company','organization','business','employer','firm','role','position','title',
                    'team','project','product','middle','initials','maiden','alias','signature','email'}:
            return None
        if terms & {'phonetic','pronunciation','pronounce','pronounced'}:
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
    if terms & {'prefer', 'preferred','want','would','should','choose','like','from','worksite','workplace'}:
        return None
    places = {key for key, nouns in RESIDENCE.items() if nouns & terms}
    if places:
        if len(places) != 1 or terms & {'employer','company','work','working','job','school','permanent',
                                        'county','tax','payroll','mailing','shipping','billing','codepoint'}:
            return None
        place = places.pop()
        if 'code' in terms and place != 'identity.postal_code':
            return None
        if re.search(r'\b(?:went|study|studied|studying|attended|attending|hire|hired|employed|hometown|'
                     r'vote|voting|grew|lived|resided|travel|visiting|preference|offices?|headquartered|'
                     r'eligible|pay|based company|employers?|willing|open|accept|interview|authorized)\b', q):
            return None
        if 'address' in terms and ('and' in terms or 'street' in terms):
            return None
        return place if place in candidates else None
    if terms & {'address','location','contact','department','employer-sponsored','start','end','date','when','how','why'}:
        return None
    if 'employment.current_company' in candidates and re.search(
            r'^(?:who|whom|for whom|which (?:firm|company)) (?:do|are) you (?:currently )?(?:work|working|employed) (?:for|by)(?: today| now)?$', q):
        return 'employment.current_company'
    if not terms & {'current','currently','present','presently','now','today','moment','employs'}:
        return None
    if terms & {'title','role','position','designation','occupation'}:
        return 'employment.current_title' if 'employment.current_title' in candidates else None
    if terms & {'employer','employs','organization','organisation','company','firm','business'}:
        return 'employment.current_company' if 'employment.current_company' in candidates else None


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
    utilization utilized utilizing utilise utilised done doing involve involved involved employed interacting interact interacted tried had gained spent time years year yrs count duration long would been with by as
    for during at career to this that tool technology software language background capacity setting
    skills skill set list enter indicate specify quantify provide share tell us state describe amount
    cumulative combined altogether overall roughly approximately estimate nearest measured expressed
    real-world firsthand first-hand put tooling worksite workplace role roles through across course
    practiced practice apply applied applying before past previously day-to-day duties environments
    environment context contexts tasks position positions part directly individually personal
    working hands-on accumulated length measured involvement time total sum years
    give report indicate state answer whether tell us know if ever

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

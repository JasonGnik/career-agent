"""Controlled vocabulary for short ATS prompts. Unknown qualifiers prevent a match."""
import re


def words(text):
    return set(re.findall(r"[a-z0-9+#]+", text))


REQUEST = words(
    "who whom what which where when is are am do does you your yours i my a an the at by of in on to for "
    "from as with that it this be would could can should we us me please kindly provide enter tell give list "
    "select type share supply indicate confirm specify state write fill choose report identify add want use "
    "like here form field application applicant candidate answer question only required"
)
CURRENT = words("current currently present presently now today moment right live living reside residing residence "
                "residential primary address based located home location actual permanent")
NAME = words("name names called legal officially official full appears appear government issued id identification "
             "document documents passport shown printed recorded records exactly")


def personal_concept(q):
    """Parse reordered noun phrases only when every word belongs to the same concept."""
    if re.search(r'\b(?:from|where) (?:are|were) you from|\bfrom$|[/;&+@]|\b(?:not|other|former|preferred location|permanent|previous|last job)\b', q):
        return ''
    terms = words(q)
    for key, aliases in (
        ('city', {'city'}), ('state', {'state'}), ('country', {'country'}),
        ('postal_code', {'postal', 'zip', 'zipcode', 'postcode'}),
    ):
        if terms & {'would', 'want', 'should', 'could', 'like', 'choose', 'use', 'from'}:
            continue
        if not terms & aliases or terms - REQUEST - CURRENT - aliases - {'code', 'located', 'situated', 'where', 'out'}:
            continue
        if key == 'state' and q.startswith('state ') and 'residence' not in terms and 'address' not in terms:
            continue
        if 'code' in terms and key != 'postal_code':
            continue
        if 'state' in terms and key != 'state' and not q.startswith('state '):
            continue
        return 'identity.' + key
    if 'name' in terms or terms & {'surname', 'forename', 'nickname'}:
        cleaned = terms - REQUEST - NAME
        if cleaned and cleaned <= {'given', 'first', 'forename'}:
            return 'identity.first_name'
        if cleaned and cleaned <= {'last', 'family', 'surname'}:
            return 'identity.last_name'
        if not cleaned and terms & {'legal', 'official', 'passport', 'id'}:
            return 'identity.legal_name'
        if (cleaned & {'preferred', 'prefer', 'nickname', 'go', 'address', 'call'} and
                cleaned <= words("preferred prefer nickname go address call normally usually rather commonly known go refer")):
            return 'identity.preferred_name'
    if terms & {'would', 'should', 'want', 'like', 'choose', 'prefer'}:
        return ''
    if not terms & words('current currently present presently now today moment'):
        return ''
    work = terms - REQUEST - words('current currently present presently today right now moment job work working hold '
                                  'held employed employment professional business organization organisation')
    if work & {'title', 'position', 'role'} and work <= {'title', 'position', 'role', 'name', 'official'}:
        return 'employment.current_title'
    if work <= {'name', 'employer', 'company', 'employs', 'employing', 'firm'} and terms & words(
            'employer company employs employing firm organization organisation'):
        return 'employment.current_company'
    return ''


def technical_experience(q):
    """Leave technology names intact, including punctuation and version numbers."""
    if re.search(r'[,;?!&]|\b(?:and|or|without|not|never|other|least|minimum|more|less|over|under|'
                 r'manage\w*|lead\w*|team|supervis\w*|certif\w*|expert|proficien\w*|familiar\w*|'
                 r'production|paid|commercial|recent\w*|since|must|willing|training|months?|days?|'
                 r'last|past year|if|required|before joining|full.time)\b', q):
        return None
    q = re.sub(r'\b(?:hands[- ]on|first[- ]hand)\b', 'practical', q)
    tokens = re.findall(r'(?:\.?[a-z0-9][a-z0-9.+#/-]*)', q)
    terms = set(tokens)
    years = bool(terms & {'years', 'year', 'yrs'})
    if not terms & words('experience experienced used use using worked working practice history background utilized'):
        return None
    if not years and terms & words('much long many describe explain example depth level rate details'):
        return None
    fillers = (REQUEST - {'state', 'i', 'use', 'go'}) | words(
        'did has have had ever any been before previously prior past previous earlier actual practical '
        'direct personally yourself experience experienced background used using worked working work '
        'done applied employed utilize utilized utilizing gained time spent during through across '
        'part jobs roles role setting environment professional professionally career workplace')
    if years:
        fillers |= words('number count total many how years year yrs length duration accumulated overall estimate '
                         'roughly approximately much long measured expressed combined')
    if q.startswith('use ') or ' use ' in q:
        fillers.add('use')
    subject = ' '.join(t for t in tokens if t not in fillers)
    if (not subject or len(subject.split()) > 3 or not re.search('[a-z]', subject)
            or set(subject.split()) & {'without', 'no', 'none', 'never', 'yet', 'why', 'only', 'not'}):
        return None
    professional = bool(terms & words('professional professionally workplace career employed jobs roles role job'))
    if years:
        return 'experience.skill_duration', dict(skill=subject, context='professional' if professional else 'general', unit='years')
    return 'experience.skill', dict(skill=subject, **({'context': 'professional'} if professional else {}))


# Strip only content-free qualifiers. Preserve dates, named jurisdictions,
# negation and comparator direction in the resulting assertion.
def time_phrases(q):
    q = re.sub(r'\b(?:at (?:any|some) (?:point|time|date)(?: in)? (?:the )?future|at a later (?:date|time)|'
               r'at (?:any|some) later (?:date|time)|in (?:the )?future|going forward|down the road)\b', 'later', q)
    q = re.sub(r'\b(?:at (?:the )?(?:present(?: time)?|moment)|at this (?:time|moment)|as of today|'
               r'as of now|right now|today|presently|currently)\b', 'now', q)
    return re.sub(r'\s+', ' ', q.replace(',', ' ')).strip()


def legal_concept(q, country):
    """Recognize jurisdiction-bound legal predicates regardless of word order."""
    from .ats_locations import label_country
    from .profile_projection import country_name

    if not country or re.search(r'[;?&/\d]|\b(?:if|unless|no|not|without|only|except|ever|none|'
                                r'restrict\w*|citizen\w*|permanent|resident|unlimited|unrestricted|'
                                r'full.time|part.time|clearance|subsidiar\w*|another|different)\b', q):
        return None
    region = country_name(country).casefold()
    if not region or label_country(country).casefold() != region:
        return None
    names = {'united states': r'(?:united states(?: of america)?|u\.?s\.?(?:a\.?)?)',
             'united kingdom': r'(?:united kingdom|u\.?k\.?)'}
    stripped, n = re.subn(r'(?<!\w)' + names.get(region, re.escape(region)) + r'(?!\w)', '', q)
    if n != 1:
        return None
    stripped = time_phrases(stripped)
    terms = words(stripped)
    base = words('please are you do have hold possess is it your for in to be by a an the of can '
                 'now present at this time within work working employment legally lawfully current '
                 'confirm whether indicate tell us under law there allow allowed authorized authorised '
                 'legal permission right entitled permitted eligible authorization authorisation '
                 'employed accept take up status does lawful valid granted given has')
    if (terms & {'work','working','employment','employed'} and not terms - base and (
            re.match(r'^(?:is it (?:legal|lawful) for you to work|can you (?:lawfully|legally) work)\b', stripped)
            or terms & words(
            'authorized authorised permitted authorization authorisation right eligible entitled permission '
            'allowed allow'))):
        return 'work_authorized', region, 'now'
    if not terms & {'sponsorship','sponsor','sponsored'} or not (
            terms & {'require','requires','need','needs','required','necessary','needed','needing','requiring'}
            or 'have to' in stripped):
        return None
    remaining = terms - words(
        'please tell us confirm whether indicate do you will would require requires requiring need needs required '
        'sponsorship sponsor sponsored visa employment employer immigration work working for in within to be is by a an the '
        'now current present at or future later point time either necessary needed needing have your from '
        'some expect anticipate any obtain seek company this being employ')
    if remaining or re.search(r'\b(?:you (?:need |have )?to sponsor|you sponsor)\b', stripped) or re.search(r'\b(?:specific|any|this|your|the) (?:company|employer)\b', stripped):
        return None
    now = bool(terms & {'now','present','current'} or
               re.search(r'\bdo you (?:need|require) .{0,48}or will you\b', stripped))
    future = bool(terms & {'future','later'})
    if not (now or future) or ('or' in terms) != (now and future):
        return None
    return 'sponsorship', region, 'both' if now and future else 'future' if future else 'now'


def prior_employment(q, company):
    """Bind the employer before parsing tense. Unknown role qualifiers stay scoped."""
    if not company or re.search(r'\b(?:worked?|working) with\b', q):
        return False
    target = r'(?<!\w)' + re.escape(company) + r"(?!\w)"
    phrase, count = re.subn(target, 'organization', q)
    if not count:
        phrase, count = re.subn(r'\b(?:our company|this company|this employer|our organization|here|us)$',
                                'organization', phrase)
    if count != 1 or re.search(r'\d|[&;/]', phrase):
        return False
    terms = words(phrase.replace("'s", ''))
    if terms - words(
            'have has had you your been were was did do are a an the employee employees employer employers '
            'employment employed employ worked work workforce staff payroll member job position role held hold organization '
            'at by with for of us here our company ever in before prior previously former formerly previous past '
            'time any point once earlier as part on to now joining from this during career history '
            'please tell indicate confirm whether there one list include included'):
        return False
    if not terms & {'employee','employees','employment','employed','employ','worked','work','staff','payroll',
                    'workforce','job','position','role','employer','employers'}:
        return False
    if not terms & {'ever','prior','previously','former','formerly','before','previous','past','once','earlier',
                    'worked','was','were','did','had','held','history'} and 'been' not in terms:
        return False
    if terms & {'now','joining'}:
        return False
    return True


def clearance_concept(q):
    if re.search(r'\b(?:have to|need to|required to)\b', q):
        return ''
    terms = words(time_phrases(q))
    if not {'security', 'clearance'} <= terms:
        return ''
    common = words('do you are have a an the security clearance currently presently now today at this time '
                   'is your current active valid please confirm whether indicate tell us still does')
    if (terms & {'hold','holder','possess','have','holding','active','valid','effect'} and
            not terms - common - words('hold holder possess holding of in possession remain remains effect')):
        return 'held'
    if (terms & {'eligible', 'qualify', 'eligibility'} and
            not terms - common - words('eligible eligibility qualify for to get obtain receive obtaining')):
        return 'eligible'
    return ''


def travel_concept(q):
    """Read the maximum even when the amount precedes the willingness question."""
    if not re.search(r'\btravel(?:ling|ing)?\b', q):
        return None
    q = re.sub(r'\b(?:a|one) quarter\b', '25%', q)
    q = re.sub(r'\b(?:one )?half\b', '50%', q)
    amount = re.search(r'\b(?:up to|as much as|at most|no more than|a maximum of|not exceeding) '
                       r'(\d{1,3})\s*(?:%|percent\b)', q)
    if not amount or int(amount[1]) > 100:
        return None
    remaining = q[:amount.start()] + ' ' + q[amount.end():]
    if re.search(r'\d|[/%&+-]', remaining):
        return None
    remaining = re.sub(r'\b(?:agree|prepared) to\b', 'willing to', remaining)
    remaining = re.sub(r'\b(?:willingness and ability|willingness)\b',
                       lambda m: 'willing and able' if 'ability' in m[0] else 'willing', remaining)
    terms = words(remaining)
    if terms - words('are you do would be will willing able open comfortable can and to with for business '
                     'travel traveling travelling of your the working work time this role position job '
                     'that involves requires trips involve require please confirm whether is it a'):
        return None
    kinds = terms & {'willing','able','open','comfortable'}
    if kinds == {'willing','able'} and 'and' in terms:
        kind = 'willing and able'
    elif len(kinds) == 1:
        kind = kinds.pop()
    else:
        return None
    return dict(kind=kind, comparator='maximum', percent=str(int(amount[1])))


def common_label(q):
    """Remove layout-only wording, retaining requirements, units and parent context."""
    q = re.sub(r'^(?:answer|choose|select|respond|indicate)(?: with)? (?:yes (?:or|/) no|yes/no)[:,-] *', '', q)
    q = re.sub(r'^(?:for (?:our|your) (?:records|application|profile)|'
               r'(?:personal|contact|employment) (?:information|details)|'
               r'(?:application|screening) question) *[:,|-] *', '', q)
    q = re.sub(r'[, ]+please$', '', q)
    return q.rstrip('?.: ')

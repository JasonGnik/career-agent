"""Local dictation parser. Return proposed answers only, never write profile facts."""
import re
from datetime import date, datetime, timedelta
from functools import cache

from . import application_intake
from .interview_schema import FIELDS, SCHEMA
from .interview_speech import normalize_speech
from .profile_import import EMAIL, PHONE

WANTED = 'families.wanted'
PLACES = 'locations.tiers'
STATUS = 'work_authorization.status'
SPONSOR = 'work_authorization.needs_sponsorship'
MINIMUM = 'pay.minimum_annual_usd'

ALIASES = {
    PLACES: {'new_york_ny': ['nyc'], 'raleigh_nc': ['raleigh', 'durham'], 'washington_dc': ['dc'], 'philadelphia_pa': ['philly'], 'san_francisco_bay_area': ['sf', 'bay area', 'san francisco'],
             'remote_us': ['us remote'], 'remote_worldwide': ['remote worldwide', 'worldwide remote']},
    'work_modes': {'on_site': ['onsite', 'in office', 'in person'], 'remote': ['work from home', 'wfh']},
    'clearance.held': {'top_secret_sci': ['ts sci']},
    'employment_types': {'temporary': ['temp']},
    STATUS: {'us_permanent_resident': ['green card', 'permanent resident'],
             'student_visa_opt': ['opt', 'cpt', 'f1 visa', 'f 1 visa'], 'work_visa_holder': ['h 1b', 'h1b', 'work visa'],
             'us_citizen': ['united states citizen', 'american citizen']},
    'degree.held': {'bachelor': ['bachelors', 'bachelor', 'bs', 'ba'], 'master': ['masters', 'master', 'mba'],
                    'doctorate': ['phd', 'ph d'], 'none': ['none']},
    'levels.keep': {'mid_senior_level': ['mid level', 'senior', 'mid senior'], 'entry_level': ['entry', 'junior']},
    WANTED: {f['const']: list(f['x-title_words']) for f in SCHEMA['$defs']['job_family']['oneOf']},
}
for family, aliases in {
    'implementation_onboarding': ['onboarding'],
    'software_engineer_fullstack': ['software engineering'],
    'qa_test_engineer': ['qa', 'quality assurance'],
    'customer_support': ['tech support'],
    'clinical_nursing': ['nursing'],
    'teaching_instruction': ['teaching'],
    'ux_design': ['ux', 'product design'],
    'data_analyst': ['data analytics'],
}.items():
    ALIASES[WANTED][family].extend(aliases)


def _words(text):
    return ' '.join(re.findall(r'\w+', text.casefold().replace("'", '').replace('’', '').replace('_', ' ')))


@cache
def _vocabulary(key):
    words = {}
    for value, title in FIELDS[key]['options'].items():
        synonyms = [value, title, *ALIASES.get(key, {}).get(value, [])]
        if key == PLACES and ',' in title:
            synonyms.append(title.split(',')[0])
        for phrase in synonyms:
            words[_words(phrase)] = value
    pattern = '|'.join(map(re.escape, sorted(words, key=len, reverse=True)))
    return words, re.compile(rf'\b({pattern})(?:s)?\b')


def _choices(key, text):
    words, pattern = _vocabulary(WANTED if key.startswith('families.') and key != 'families.unlisted_action' else key)
    return list(dict.fromkeys(words[m[1]] for m in pattern.finditer(_words(text))))


def _tiers(text):
    tiers = [['remote_us'] if _words(group) == 'remote' else _choices(PLACES, group)
             for group in re.split(r'\b(?:then|followed by|next)\b|>', text, flags=re.I)]
    return tiers if all(tiers) and (len(tiers) > 1 or _words(text) != 'remote') else None


def _limits(text):
    limits = []
    for part in re.split(r'\band\b|,', text, flags=re.I):
        family, level = _choices(WANTED, part), _choices('levels.keep', part)
        if len(family) != 1 or len(level) != 1:
            return None
        limits.append({'family': family[0], 'max_level': level[0]})
    return limits


SMALL = 'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split()
TENS = 'twenty thirty forty fifty sixty seventy eighty ninety'.split()
NUMBERS = {**dict(zip(SMALL, range(20))), **dict(zip(TENS, range(20, 100, 10)))}
NUMBER = '|'.join(NUMBERS)


def _digits(text):
    text = re.sub(r'\bgrand\b', 'thousand', text)
    text = re.sub(r'(?<=\d),(?=\d{3}\b)', '', text)
    text = re.sub(rf'\b({NUMBER})\b', lambda m: str(NUMBERS[m[1]]), text)
    text = re.sub(r'\b([2-9])0[ -]([1-9])\b', r'\1\2', text)
    text = re.sub(r'\b(\d) hundred\b', r'\g<1>00', text)
    text = re.sub(r'\b([1-9]00)(?: and)? (\d{1,2})(?= *(?:thousand|k)\b)',
                  lambda m: str(int(m[1]) + int(m[2])), text)
    return re.sub(r'\b(\d+) and a half\b', r'\1.5', text)


def _start(text):
    if text.lower() in ('today', 'immediately', 'right away'):
        return date.today().isoformat()
    if m := re.fullmatch(r'(?:in )?(\d{1,3}) (day|week)s?(?: from (?:now|today))?', _digits(text.lower())):
        return (date.today() + timedelta(days=int(m[1]) * (7 if m[2] == 'week' else 1))).isoformat()
    for fmt in ('%Y-%m-%d', '%B %d %Y', '%b %d %Y'):
        try:
            return datetime.strptime(text.replace(',', ''), fmt).date().isoformat()
        except ValueError:
            continue


def _contact(key, text):
    if key == 'email':
        if m := EMAIL.search(text):
            return m[0]
    if key == 'phone':
        if m := PHONE.search(text):
            return m[0]
        if m := re.search(r'(?<![\w-])\+?\d{10,15}(?![\w-])', text):
            return m[0]
    if key == 'linkedin_url':
        if m := re.search(r'(?:https?://)?(?:www\.)?linkedin\.com/in/[\w%-]+/?', text, re.I):
            return m[0] if '://' in m[0] else 'https://' + m[0]


def _answer(key, text):
    kind = FIELDS[key]['kind']
    clean = text.strip(' .,:')
    said = clean.lower()
    if not clean or UNCERTAIN.search(said):
        return None
    if kind == 'boolean':
        if said in ('yes', 'true', 'yeah', 'yep', 'sure'):
            return True
        if said in ('no', 'false', 'nope', 'nah'):
            return False
        return None
    if key == 'start_date':
        return _start(clean)
    if key in ('email', 'phone', 'linkedin_url'):
        return _contact(key, clean)
    if kind == 'text':
        if key == 'legal_name' and (len(clean.split()) < 2 or re.search(r'\w+\.\w{2,}', clean)):
            return None
        return clean
    if kind == 'number':
        match = re.fullmatch(r'(?:usd *|\$ *)?(\d{1,9}(?:\.\d+)?) *(k|thousand)? *(?:years?|dollars?|jobs?)?', _digits(said))
        if match:
            value = float(match[1]) * (1000 if match[2] else 1)
            return int(value) if value.is_integer() else value
        return None
    if said == 'none' and kind in ('multi', 'limits', 'list'):
        return []
    if kind == 'list':
        return re.split(r'\s*(?:,|\band\b)\s*', clean, flags=re.I)
    if NEGATIVE.search(said) and said not in ('no degree', 'no us work authorization yet'):
        return None
    if kind == 'tiers':
        return _tiers(clean)
    if kind == 'limits':
        return _limits(clean)
    if key in ('travel.cut_above', 'travel.rank_lower_above'):
        if m := re.fullmatch(r'(\d+) *(?:%|percent)?', _digits(said)):
            return next((v for v in FIELDS[key]['options'] if v.endswith('_' + m[1])), None)
    choices = _choices(key, clean)
    if kind == 'multi':
        return choices or None
    if len(choices) == 1:
        return choices[0]


REQUIREMENT = re.compile(r'\b(?:employer requires|posting|job ad|requires|requirements?|required|applicants? must|must have)\b')
UNCERTAIN = re.compile(r"\b(?:maybe|might|unsure|not sure|depends|uncertain|don't know|if|possibly)\b")
NEGATIVE = re.compile(r"\b(?:no|not|never|can't|cannot|won't|don't|wouldn't|without|unwilling|unable)\b")
NEGATIONS = {
    SPONSOR: r"no (?:visa )?sponsorship|(?:don't|do not|won't|will not|never) (?:need|require) (?:visa )?sponsorship|sponsorship (?:is )?not (?:needed|required)",
    'authorized': r'not authorized to work in (?:the )?(?:us|usa|united states)|no us work authorization',
    'willing_to_relocate': r"(?:won't|cannot|can't|not willing to|not open to|unwilling to) (?:move|relocate)|no (?:relocation|moving)",
    'clearance.will_obtain': r"(?:won't|not willing to|unwilling to) (?:get|obtain) (?:a )?(?:higher )?clearance",
    'has_restrictive_agreement': r'no (?:non[ -]?compete|restrictive agreement)',
}
AFFIRMATIONS = {
    SPONSOR: r'(?:need|require) (?:visa )?sponsorship',
    'authorized': r'authorized to work (?:in )?(?:the )?(?:us|usa|united states)',
    'willing_to_relocate': r"(?:willing to|open to|can|will|i'd|i'll) (?:move|relocate|relocation|relocating)",
    'clearance.will_obtain': r'(?:willing to|can|will) (?:get|obtain) (?:a )?(?:higher )?clearance',
    'has_restrictive_agreement': r'(?:have|signed|under) (?:a )?(?:non[ -]?compete|restrictive agreement)',
}


def _facts(clause):
    negative = NEGATIVE.search(clause)
    for key, pattern in (NEGATIONS if negative else AFFIRMATIONS).items():
        if key == SPONSOR and re.search(r'\b(?:in|for|from) (?!the us\b|us\b|usa\b|the united states\b)', clause):
            continue
        if re.search(rf'\b(?:{pattern})\b', clause):
            yield key, not negative
    if re.search(r'\bno (?:active |security )?clearance\b', clause):
        yield 'clearance.held', 'none'
    if re.search(r'\bno (?:college )?degree\b', clause):
        yield 'degree.held', 'none'
    if negative:
        return
    if re.search(r"^(?:my |i'm |i am |i have |i hold |i'm currently |i've got )?(?:on )?(?:an? )?(?:us |united states |american |green card|permanent resident|work visa|student visa|opt|cpt|h[ -]?1b)", clause):
        yield STATUS, _answer(STATUS, clause)
    if re.search(r"\b(?:bachelor'?s?|master'?s|doctorate|phd|associate degree|mba)\b", clause):
        if not re.search(r'\b(?:pursuing|working on|studying|finishing|towards?|required)\b', clause):
            yield 'degree.held', _answer('degree.held', clause)
    if re.search(r'\b(?:hold|active|have|current) (?:an? )?(?:active )?(?:top )?(?:secret|public trust|ts[ /]sci)\b', clause):
        yield 'clearance.held', _answer('clearance.held', clause)
    if m := re.search(r'\b(\d+(?:\.\d+)?) (?:years?|yrs?) (?:of )?(?:(?:relevant|work|professional) )?experience\b', clause):
        yield 'years.experience', _answer('years.experience', m[1])
    if m := re.search(r'\b(\d+) months? (?:of )?(?:relevant )?experience\b', clause):
        if int(m[1]) % 6 == 0:
            yield 'years.experience', int(m[1]) / 12
    if m := re.search(r"\b(\d+ (?:days?|weeks?|months?))'? (?:of )?notice\b", clause):
        yield 'notice_period', m[1]


def _preferences(clause, travel):
    if m := re.search(r"\b(?:exclude|avoid|don't want|do not want|no|not) (.+)", clause):
        yield 'families.excluded', _choices(WANTED, m[1]) or None
    if NEGATIVE.search(clause):
        return
    if m := re.search(r'\b(\d{1,4}) *(?:jobs?|picks?|applications?)? *(?:(?:a |per |each |every |/)(week|day)|(daily|weekly))\b', clause):
        yield 'picks', int(m[1])
        yield 'period', m[2] or {'daily': 'day', 'weekly': 'week'}[m[3]]
    if m := re.search(r'\bstretch (?:by |up to )?(\d+(?:\.\d+)?) (?:extra )?years?', clause):
        yield 'years.stretch', _answer('years.stretch', m[1])
    if m := re.search(r'\b(?:at least|minimum(?: annual)?(?: salary| pay)?(?: is| of)?|(?:salary |pay |my )?floor(?: is)?) *\$? *(\d+(?:\.\d+)? *(?:k|thousand)?)\b', clause):
        if re.search(r'\$|\d *k\b|thousand|salary|pay|dollars|\d{5}', m[0]):
            yield MINIMUM, _answer(MINIMUM, m[1])
    if m := re.search(r'\b(?:expected salary|salary expectation|salary ask|tell employers) *(?:is |of )?\$?(\d+(?:\.\d+)? *(?:k|thousand)?)\b', clause):
        yield 'salary_expectation', _answer('salary_expectation', m[1])
    if 'travel' in clause and not re.search(r'\bprefer\b', clause):
        if m := re.search(r'\b(?:travel (?:up to |limit (?:is )?)?|(?:up to|max(?:imum)?) )(\d+) *(?:%|percent)', clause):
            yield 'travel.cut_above', _answer('travel.cut_above', m[1])
    if travel and (m := re.search(r'\bprefer (?:travel )?(?:up to |under )?(\d+) *(?:%|percent)', clause)):
        yield 'travel.rank_lower_above', _answer('travel.rank_lower_above', m[1])
    if re.search(r'\b(?:forget|my current|my clients?|used to|previously|i work|worked|my last|i was|my previous|i live|based in)\b', clause):
        return
    if re.search(r'\b(?:in|near|around|prefer|locations?|work|then|priority|tied|only|hybrid|remote|onsite|or)\b', clause):
        yield PLACES, _tiers(clause)
    level_text = clause.replace('account executive', '')
    if re.search(r'\b(?:senior|junior|mid[ -]level|entry[ -]level|director|executive)\b', level_text):
        if not re.search(r"\b(?:i'm|i am|my title|as an?)\b", clause) or re.search(r'\b(?:want|looking for|seeking)\b', clause):
            yield 'levels.keep', _choices('levels.keep', level_text) or None
    for key in ('work_modes', 'employment_types'):
        yield key, _choices(key, clause) or None


def _families(said):
    if m := re.match(r"(.+?) (?:is |are )?what i'm (?:after|looking for)\b", said):
        if not NEGATIVE.search(m[1]) and not UNCERTAIN.search(m[1]):
            yield WANTED, _choices(WANTED, m[1]) or None
    for part in re.split(r"\b(?:but|and i|and (?:no|not)|except)\b|,\s*(?=i |i'|no |not |open to|avoid|exclude)", said):
        if NEGATIVE.search(part) or UNCERTAIN.search(part):
            continue
        if m := re.search(r"\b(want|looking for|targeting|seeking|prefer|open to|consider|shooting for|switch(?:ing)? (?:in)?to) (.+)", part):
            key = 'families.nearby' if m[1] in ('open to', 'consider') else WANTED
            yield key, _choices(WANTED, m[2]) or None


def _natural(sentence):
    for key in ('email', 'phone', 'linkedin_url'):
        if value := _contact(key, sentence):
            yield key, value
    sentence = EMAIL.sub(',', sentence)
    for key, cue in (
        ('legal_name', r"(?:my (?:legal )?name is|(?:the |my )?name's|call me(?! (?:at\b|on\b|\d)))"),
        ('city', r"(?:i live in|based in|my city is|home's)"),
        ('current_company', r'(?:(?:i )?work (?:at|for)|(?:my )?(?:current )?(?:company|employer) is)'),
        ('start_date', r'(?:i (?:can|could) start|available(?: to start)?)(?: on)?'),
    ):
        if m := re.search(rf"\b{cue} (.+?)(?:,(?! \d{{4}})|\b(?:and|i|with|but|my|(?<!from )now|just|email|phone|actually)\b|$)", sentence, re.I):
            if key in ('legal_name', 'city') and ('@' in m[1] or len(m[1].split()) > 5):
                continue
            yield key, _answer(key, m[1])
    said = _digits(sentence.casefold())
    said = re.sub(r',\s*or (?=[^.,]*\bsame priority\b)', ' or ', said)
    said = re.sub(r',\s*and (?=([a-z ]+),? tied\b)', ' and ', said)
    said = re.sub(r',\s*(?=then\b|followed by\b)', ' ', said)
    said = re.sub(r'(?<=\d)-(?=weeks?\b|years?\b)', ' ', said)
    said = re.sub(r"^(?:(?:oh|um+|uh+|yeah|okay|so|well|like)[ ,]+)+", '', said)
    yield from _families(said)
    said = re.sub(r'\b(requires?|must have) ([^,]+),\s+(?=(?:an? )?active )', r'\1 \2 and ', said)
    for clause in re.split(r",|\bbut\b|\band (?=i\b|need|want|no\b|can\b|will|won't|don't|do not|prefer|open to)", said):
        clause = clause.strip()
        if not UNCERTAIN.search(clause) and not REQUIREMENT.search(clause):
            yield from _facts(clause)
            yield from _preferences(clause, 'travel' in said)


LABELS = {field['label'].lower(): key for key, field in FIELDS.items() if key not in application_intake.FIELDS}
LABEL = '|'.join(map(re.escape, sorted(LABELS, key=len, reverse=True)))
PREFIX = re.compile(rf'^(?:my )?({LABEL})\b(?: is| are)?[ :,]+(.+)$', re.I)
SEPARATOR = re.compile(rf'[;\n]|\.(?=\s|$)|,\s*(?=(?:my )?(?:{LABEL})\b)', re.I)


RUN_ON = re.compile(
    r"\s+(?:and )?(?=(?:i (?:live|want|need|am|have|hold|can|will|won't|don't|would|work|prefer)\b"
    r"|i'm\b|i've got\b|my (?:name|legal name|email|phone|number|minimum|salary|floor|employer)\b"
    r"|no (?:sponsorship|clearance|degree|noncompete|relocation)\b|(?:phone|email) is\b))",
    re.I,
)


def _proposals(text, focus):
    summary = re.search(r'(?:^|[.;\n] +)summary[ :]+(.+)$', text, re.I | re.S)
    if summary:
        yield 'summary', summary[1].strip()
        text = text[:summary.start()]
    if 'clearance' in text.casefold():
        text = re.sub(r'\b(get|obtain) one\b', r'\1 clearance', text, flags=re.I)
    text = re.sub(r"\s+(?=not ([\w-]+))", lambda m: ', ' if _choices(WANTED, m[1]) else ' ', text, flags=re.I)
    text = re.sub(r"\band (?=\w+(?: \w+)? (?:picks|jobs|applications)\b)", ", ", text, flags=re.I)
    text = re.sub(r"\band (?=my (?:green card|work visa)\b)", ". ", text, flags=re.I)
    text = re.sub(r"\b(?:hey|hi|hello) ([\w'-]+ [\w'-]+) here (?:that's|that is) my (?:legal )?name\b", r"My name is \1.", text, flags=re.I)

    def boundary(match):
        preceding = text[max(0, match.start() - 70):match.start()].rsplit('.', 1)[-1]
        if UNCERTAIN.search(preceding.casefold()) or re.search(r'\b(?:whether|think|wish|guess|asked|says?|what|experience|summary|about|before|unless)$', preceding, re.I):
            return match[0]
        return '. '

    text = RUN_ON.sub(boundary, text)
    text = re.sub(r'\b(years? of (?:relevant )?experience) (?=it is\b|maybe\b)', r'\1. ', text, flags=re.I)
    text = re.sub(r'\b(travel[^.!?]{0,40}(?:%|percent))\.\s+(?=prefer\b)', r'\1, ', text, flags=re.I)
    text = re.sub(r'\b(i can start)[.,] +(?=\d|[a-z]+ \d)', r'\1 ', text, flags=re.I)
    sentences = [s.strip() for s in SEPARATOR.split(re.sub(r'\bu\.s\.', 'US', text, flags=re.I)) if s.strip()]
    for sentence in sentences:
        if m := PREFIX.match(sentence):
            key = LABELS[m[1].lower()]
            value = _answer(key, m[2])
            if value is not None:
                yield key, value
                if key in ('email', 'phone'):
                    other = 'phone' if key == 'email' else 'email'
                    if contact := _contact(other, m[2]):
                        yield other, contact
                continue
        if focus in FIELDS and len(sentences) == 1:
            field = FIELDS[focus]
            exact = any(_words(sentence) in (_words(k), _words(title)) for k, title in field['options'].items())
            if exact or field['kind'] in ('limits', 'list'):
                value = _answer(focus, sentence)
                if value is not None:
                    yield focus, value
                    continue
        natural = [(k, v) for k, v in _natural(sentence) if v is not None]
        if focus == PLACES and all(key in (PLACES, 'work_modes') for key, _ in natural):
            if places := _answer(PLACES, sentence):
                yield PLACES, places
                continue
        yield from natural


SKIP = re.compile(r"\b(?:skip|pass|rather not|come back|prefer not to answer|later please)\b", re.I)
CORRECTION = re.compile(
    r"\b(?:wait no (?!make that)|actually nah |(?:sorry )?(?:i misheard you|wrong one)[ ,.!]+|"
    r"(?:(?:actually|wait|sorry)[ ,]+(?:no[ ,]+)?)?(?:make that|scratch that|correction|i meant)\b)[ ,:.!]*",
    re.I,
)


def _segment(text, focus):
    proposed = {}
    ambiguous = set()
    for key, value in _proposals(text, focus):
        if value is None:
            continue
        if key in proposed and proposed[key] != value:
            if FIELDS[key]['kind'] == 'multi':
                value = list(dict.fromkeys(proposed[key] + value))
            else:
                ambiguous.add(key)
        proposed[key] = value
    if focus == 'experience_summary' and focus not in proposed and proposed.keys() == {'years.experience'}:
        proposed[focus] = text
    if SPONSOR in proposed and re.search(
            r'\bsponsorship\b[^.;!?]{0,70}\b(?:for now|at present|currently|not now|right now|now but|now, but|later|next year|in the future|eventually)\b',
            text, re.I):
        ambiguous.add(SPONSOR)
    if proposed.get(SPONSOR) and re.search(r"\bi (?:need|require) (?:visa )?sponsorship in the future\b", text, re.I) and not NEGATIVE.search(text.casefold()):
        ambiguous.discard(SPONSOR)
    if not UNCERTAIN.search(text.casefold()) and re.search(
            r"\b(?:i will|i'll) (?:need|require) (?:visa )?sponsorship (?:later|next year|in the future|eventually)\b", text, re.I):
        if re.search(r"\b(?:don't|do not) need (?:visa )?sponsorship (?:right )?now\b", text, re.I):
            proposed[SPONSOR] = True
            ambiguous.discard(SPONSOR)
    if not proposed and focus in FIELDS and not SKIP.search(text) and not UNCERTAIN.search(text.casefold()):
        if REQUIREMENT.search(text.casefold()) and FIELDS[focus]['kind'] != 'text':
            return {}, ambiguous
        if focus in ('city', 'legal_name'):
            if _choices(WANTED, text):
                return {}, ambiguous
            if re.search(r"\b(?:i|my|need|want|can|yes|no|not|please|and|have|the|uh|um|well|okay|sorry|actually|by the way)\b", text, re.I):
                return {}, ambiguous
            if not re.fullmatch(r"[\w'’ .,-]{2,100}", text) or len(text.split()) > 5:
                return {}, ambiguous
        if focus.startswith('families.') and re.search(r'\b(?:have|degree|previously|used to|worked)\b', text, re.I):
            return {}, ambiguous
        proposed[focus] = _answer(focus, text)
    return {k: v for k, v in proposed.items() if v is not None}, ambiguous


def interpret(text: str, focus: str | None = None, existing=None):
    text = normalize_speech(text.strip().replace('’', "'"))
    existing = existing or {}
    applications, conflicts, remaining = application_intake.partition(text, existing)
    if application_intake.is_reference(focus):
        contacts = {key: value for key, value in applications.items() if application_intake.is_reference(key)}
        if len(contacts) > 1 or conflicts:
            return {k: v for k, v in contacts.items() if k not in conflicts}, conflicts.intersection(contacts)
        return application_intake.focused_answer(focus, text), set()
    if focus and application_intake.history_field(focus):
        return application_intake.focused_answer(focus, text), set()
    if applications:
        focus = None
    text = remaining
    text = re.sub(r'\b(years? of experience) (?:away|wait),? no,? only (?=\d+ years?)',
                  r'\1. make that ', text, flags=re.I)
    segments = CORRECTION.split(text)
    initial_focus = None if focus in application_intake.FIELDS else focus
    proposed, ambiguous = _segment(segments[0], initial_focus)
    if not proposed and focus in application_intake.FIELDS:
        applications = application_intake.focused_answer(focus, text)
    ambiguous.update(conflicts)
    for segment in segments[1:]:
        previous = next(reversed(proposed), focus)
        first = re.split(r',\s*(?!\d{3}\b)|[;\n]|\.(?=\s|$)', segment, maxsplit=1)[0]
        replacement = {}
        if previous != 'city' and _choices(PLACES, first) and PLACES in proposed and len(_words(first).split()) <= 4:
            replacement[PLACES] = _tiers(first)
        elif previous in FIELDS and FIELDS[previous]['kind'] == 'number':
            replacement[previous] = _answer(previous, first)
        updates, conflicts = _segment(segment, previous)
        updates.update({k: v for k, v in replacement.items() if v is not None})
        proposed.update(updates)
        ambiguous.difference_update(updates)
        ambiguous.update(conflicts)
    if match := re.search(r'\bmake (?:my |the )?(first|second|third|fourth) choice (?:to )?([^.,;!?]+)', text, re.I):
        rank = ('first', 'second', 'third', 'fourth').index(match[1].lower())
        tiers = list(proposed.get(PLACES, existing.get(PLACES, [])))
        places = _choices(PLACES, match[2])
        if places and rank < len(tiers) and not UNCERTAIN.search(text.casefold()) and not NEGATIVE.search(match[2].casefold()):
            tiers[rank] = places
            proposed[PLACES] = tiers
    proposed.update(applications)
    if 'degree.held' not in proposed:
        levels = {application_intake.degree_level(value) for key, value in applications.items()
                  if key == 'credential' or key.endswith('.degree')}
        if levels - {None}:
            levels.add(existing.get('degree.held'))
            proposed['degree.held'] = next(d for d in reversed(FIELDS['degree.held']['options']) if d in levels)
    return {k: v for k, v in proposed.items() if k not in ambiguous}, ambiguous


def extract(text: str, focus: str | None = None) -> dict:
    return interpret(text, focus)[0]

"""Closed vocabulary for a single confirmed fact. Unconsumed wording fails closed."""
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
import re

from .application_judgment import normalize


@dataclass(frozen=True)
class Fact:
    topic: str
    intent: str = ''
    place: str = ''
    frequency: str = ''
    unit: str = ''
    stage: str = ''


# Longest token match. Unknown tokens, including punctuation, survive for the
# topic grammar to reject. Never remove arbitrary words between recognized spans.
_TOKEN = re.compile(r"\w+(?:'\w+)?|[^\w\s]")
_PREFIXES = {
    'context': (
        'for our records', 'for our planning purposes', 'for planning purposes', 'for scheduling purposes',
        'for the purposes of this application', 'for this application', 'in your response', 'in your answer', 'for your application', 'for our information', 'for our reference',
        'to help us plan', 'to help us better understand', 'in the space provided',
        'in the field below', 'in the box below', 'as part of your application',
    ),
    'polite': (
        'please', 'kindly', 'please kindly', 'if applicable', 'if available', 'where applicable',
        'if you have one', 'if any', 'optional',
    ),
    'question': (
        'could you', 'can you', 'would you', 'will you', 'would you mind', 'may we ask you to',
        'we ask that you', 'we ask you to', 'we would like you to', "we'd like you to",
        'please take a moment and', 'would you be able to', 'would you be so kind as to', 'we kindly ask you to', 'we would appreciate it if you could',
        "we'd appreciate it if you could", 'could you take a moment to', 'please take a moment to',
    ),
    'request': (
        'insert', 'provide', 'provide us with', 'providing', 'enter', 'state', 'share', 'share with us',
        'sharing', 'add', 'paste', 'specify', 'list', 'indicate', 'indicating', 'confirm',
        'confirming', 'confirm for us', 'give us', 'give', 'tell us', 'telling us', 'tell me',
        'let us know', 'letting us know', 'let me know', 'type', 'type in', 'fill in', 'fill out',
        'supply', 'select', 'include', 'report', 'input', 'write', 'write down', 'submit',
        'disclose', 'advise', 'advise us', 'clarify', 'inform us', 'choose', 'provide details of', 'specify below', 'indicate below',
        'tell us about', 'help us understand', 'let us know below', 'confirm to us', 'indicate to us',
        'answer', 'answer the following', 'answer the following question', 'respond to the following question',
        'we would like to know', "we'd like to know", 'we need to know', 'we want to know',
        'we would like you to indicate', 'we would like you to provide', 'may we know',
    ),
}
_PREFIX = {tuple(_TOKEN.findall(phrase)): kind for kind, phrases in _PREFIXES.items() for phrase in phrases}
_LONGEST = max(map(len, _PREFIX))


def _unwrap(q: str) -> str:
    tokens = list(_TOKEN.finditer(q))
    words = tuple(t[0] for t in tokens)
    offset = consumed = 0
    requested = modal = False
    while offset < len(words):
        for size in range(min(_LONGEST, len(words) - offset), 0, -1):
            kind = _PREFIX.get(words[offset:offset + size])
            if kind:
                break
        if words[offset:offset + 2] == ('state', 'of'):
            break
        if not kind or (kind == 'question' and (modal or requested)):
            break
        offset += size
        if words[offset:offset + 1] in ((',',), (':',)):
            offset += 1
        modal |= kind == 'question'
        requested |= kind == 'request'
        # Keep "can you" in "can you drive", even after a polite prefix.
        if not modal or requested:
            consumed = offset
    if consumed == len(tokens):
        return ''
    q = q[tokens[consumed].start():]
    if requested:
        q = re.sub(r"^(?:whether|if|that) ", "", q)
        q = re.sub(r"^(?:here|below|in the (?:field|box|space) (?:provided|below))[:,]? ", "", q)
        q = re.sub(r"^(?:what|which) (.+) (is|are|was|were)$", r"what \2 \1", q)
        q = re.sub(r"^when (.+) expires$", r"when does \1 expire", q)
        q = re.sub(r"^how long (.+) is$", r"how long is \1", q)
    return q


_OPTIONAL = r"(?:if applicable|if any|if you have one|if available|if you have any|if relevant|if one exists|optional|where applicable)"
_SUBJECT = r"(?:the )?(?:applicant|candidate)"
_AUXILIARIES = {'does': 'do', 'is': 'are', 'has': 'have', 'can': 'can', 'would': 'would', 'will': 'will'}
_SPELLINGS = {
    'on site': 'onsite', 'linked in': 'linkedin', 'fulltime': 'full time',
    'licence': 'license', 'programme': 'program', 'preffered': 'preferred',
    "you've": "you have", "you'd": "you would", "you're": "you are", "you'll": "you will", "what's": "what is",
    "you currently are": "you are currently",
    "at the moment": "currently", "at this time": "currently", "right now": "currently",
    "presently": "currently", "at present": "currently", "now": "currently",
}
_SPELLING = re.compile(rf"\b({'|'.join(_SPELLINGS)})\b")
_UNSAFE = re.compile(
    r"\b(?:and|or|if|except|only|but|next year|next month|tomorrow|future|friend|relative)\b"
)


def _wording(label: str) -> str:
    q = normalize(label).replace('’', "'").rstrip('?.:! 🔍')
    q = re.sub(r" ?[-‐‑–—] ?", " ", q)
    q = _SPELLING.sub(lambda m: _SPELLINGS[m[0]], q)
    for _ in range(3):
        q = re.sub(rf"[, ]+\(?(?:{_OPTIONAL}|please|here|below|with us|in the (?:field|box|space) "
                   r"(?:provided|below)|thank you)\)?$", "", q).rstrip('?.:! ')
    q = _unwrap(q)
    q = re.sub(r"^(?:what|which) (?:is|would be) (?:your |the )?", "", q) if 'offer' not in q else q
    q = re.sub(r"^(?:what|which) (.+?) (?:do you|would you) prefer to be (?:called|addressed) by$", r"preferred \1", q)
    q = re.sub(r"^how (?:may|can|should|would) (?:we|you like us to) (?:refer to|address|call) you$", "preferred name", q)
    q = re.sub(r"^(?:are you|you are) (?:currently )?in possession of ", "have ", q)
    q = re.sub(r"^is it (?:the case|true) that ", "", q)
    q = re.sub(r"^you have (?:ever )?(?=taken|sat |completed|written)", "have you ", q)
    q = re.sub(r"^currently,? ", "", q)
    q = re.sub(r" currently$", "", q)
    q = re.sub(r"^whether ", "", q)
    q = re.sub(r"^is it possible for you to ", "able to ", q)
    q = re.sub(r"^is (.+) something (?:that )?you (?:can|are able to) do$", r"able to \1", q)
    q = re.sub(r"^is (.+) something (?:that )?you (?:would|will) consider$", r"consider \1", q)
    q = re.sub(r"^you (can|could|would|will|did) ", r"\1 you ", q)
    q = re.sub(r"^you have (?=(?:ever |already |previously )?received )", "have you ", q)
    q = re.sub(r"^have you (?=(?:an? |any |other |access |your own |the ability ))", "have ", q)
    q = re.sub(rf"\b{_SUBJECT}'s ", "your ", q)
    q = re.sub(rf"^({'|'.join(_AUXILIARIES)}) {_SUBJECT} ", lambda m: _AUXILIARIES[m[1]] + ' you ', q)
    if not re.search(r"adjustment|accommodation|accessibility|license|assistance|support|offer|deadline", q):
        q = re.sub(r"^(?:what(?: is| are|'s)|which is) ", "", q)
    q = re.sub(r"^(?:your |the |applicant |candidate )", "", q)
    q = re.sub(r"^(?:do you |are you |you are |you )", "", q)
    q = re.sub(r"^(?:currently |presently |at present,? )", "", q)
    q = re.sub(r"^(?:would|will) (?:you )?(?:be )?"
               r"(?=able|available|willing|open|prepared|comfortable|consider|need|require)", "", q)
    q = re.sub(r"^(?:can|could)(?: you)? (?:currently )?", "able to ", q)
    q = re.sub(r"^(?:in need of|require|have a need for) ", "need ", q)
    q = re.sub(r"^(?:is|are) there |^there (?:is|are) ", "there ", q)
    q = re.sub(r"^(have|hold|there|possess|need|able to) currently ", r"\1 ", q)
    return q


def _name(q: str) -> Fact | None:
    if re.fullmatch(r"if you have a middle name,? what is it|have a middle name\? if so,? (?:please )?"
                    r"(?:provide|enter|share) it", q):
        return Fact('middle name')
    q = re.sub(r"^(?:what|which) (?:first )?name (?:would you (?:like|prefer) to go by|"
               r"(?:can|should|may) we use (?:when|in) addressing you)$", "preferred name", q)
    q = re.sub(r"\b(?:entire|complete)\b", "full", q)
    q = re.sub(r"\b(?:given|first) name that you prefer\b", "preferred name", q)
    q = re.sub(r"^(?:full )?(?:legal )?middle name(?: in full| spelled out)$", "middle name", q)
    q = re.sub(r"\b(?:nick name|nickname)\b", "nickname", q)
    if re.fullmatch(r"(?:preferred |chosen )?nickname|(?:preferred|chosen) (?:first )?name"
                    r"(?: ?(?:/|or) ?nickname| \(nickname\))?|nickname or preferred name", q):
        return Fact('preferred name')
    q = re.sub(r"\bnickname\b", "name", q)
    q = re.sub(r"\bexactly as ", "as ", q)
    q = re.sub(r"\bas it is ", "as ", q)
    q = re.sub(r"\bon (?:your )?(?:passport|official documents|government documents|legal documents|government issued identification)$", "on id", q)
    q = re.sub(r"\bname\(s\)", "names", q)
    if re.fullmatch(r"(?:full )?(?:legal middle|middle legal|middle) names?", q):
        return Fact('middle name')
    if q == 'middle initial':
        return Fact(q)
    q = re.sub(r"^name in full as ", "full name as ", q)
    q = re.sub(r"^(?:full )?legal name (?:as (?:it )?appears )?on id$", "full legal name", q)
    original = q
    q = re.sub(r"[, ]+\(?(?:(?:including|include|with|inclusive of) (?:(?:your|any) )?middle names?(?: if applicable)?|"
               r"first,? middle,? (?:and |& )?(?:last|family)(?: names?)?)\)?$", "", q)
    q, official = re.subn(r"[, ]+\(?as (?:it )?(?:appears|appearing|shown|listed|printed|stated|written|found) on "
                          r"(?:your )?(?:government(?: issued)? |official )?(?:photo )?(?:id|identification)\)?$", "", q)
    if re.fullmatch(r"(?:full |complete )?legal (?:full )?name(?: in full| \(full\))?", q) or (
            official and q == 'full name'):
        return Fact('legal name')
    if original != q:
        return None
    q = re.sub(r"^(?:what |which )?(?:first )?name (?:that )?you would ", "name you ", q)
    q = re.sub(r"^what (?:do|should|can|may|would) you like (?:for )?us to ", "you like us to ", q)
    q = re.sub(r"^what (?:do|should|can|may) we call you by$", "preferred name", q)
    q = re.sub(r"^name (?:you )?(?:like|prefer) to use$", "preferred name", q)
    q = re.sub(r"^(?:by )?(?:what|which) name (?:do|would) you ", "name you ", q)
    q = re.sub(r"^(?:what|how) (?:do|would) you ", "you ", q)
    q = re.sub(r"\b(?:would )?(?:prefer|like) to ", "prefer to ", q)
    q = re.sub(r"^(?:what|which) name (?:should|can|may) we (?:use(?: for you)?|call you(?: by)?|address you by)$", "preferred name", q)
    q = re.sub(r"^(?:name )?you (?:would )?(?:prefer|like) (?:we|us to) (?:use|call you|address you)(?: by| for you)?$", "preferred name", q)
    q = re.sub(r"^name (?:that )?you (?:usually |normally |commonly )?go by$", "preferred name", q)
    q = re.sub(r"^(?:what |how )?(?:name )?you (?:would )?(?:prefer|like) to be (?:called|addressed|known)(?: by| as)?$", "preferred name", q)
    if re.fullmatch(r"preferred (?:first )?name(?: (?:/|or) nickname)?|"
                    r"name (?:that )?you (?:prefer|go by|prefer to go by|(?:would )?like us to use)|"
                    r"(?:name )?you (?:prefer to be (?:called|addressed)|(?:(?:would )?like|prefer) us to call you)|"
                    r"(?:what|how) (?:should|can|may) we (?:call|address) you", q):
        return Fact('preferred name')


def _notice(q: str) -> Fact | None:
    q = re.sub(r"\b(?:would|will) you be (?:contractually )?(?:required|obliged) to ", "must you ", q)
    q = re.sub(r"\bare you contractually required to ", "must you ", q)
    q = re.sub(r"^how much notice do you owe ", "notice required by ", q)
    q = re.sub(r"^(?:how much|what) notice (?:is|would be) required (?:of|from) you$", "notice period", q)
    q = re.sub(r"^(?:length|duration) of (?:your |the )?(?:current )?notice period$", "notice period", q)
    q = re.sub(r"^(?:what|how long) (?:is|would be) (?:your |the )?", "", q)
    q = re.sub(r" (?:before (?:you )?(?:leave|leaving|resign|resigning)(?: (?:your )?(?:current )?job)?)$", "", q)
    q = re.sub(r"\b(?:advance warning|advance notice|prior notice|notification period)\b", "notice", q)
    q = re.sub(r"\b(?:notice time|notice duration|period of notice)\b", "notice period", q)
    q = re.sub(r"\b(?:how long a notice period|how long of a notice period)\b", "notice period", q)
    q = re.sub(r"\b(?:duration|amount|period) of notice\b", "length of notice", q)
    q = re.sub(r"\b(?:obligated|obliged|expected|bound) to ", "required to ", q)
    q = re.sub(r"\b(?:provide|serve|work out|give to)\b", "give", q)
    q = re.sub(r"\b(?:your |the )?(?:current |present )?(?:employer|company|organization)\b", "employer", q)
    q = re.sub(r"\b(?:days?|weeks?|months?)\(s\)", lambda m: m[0].split('(')[0].rstrip('s') + 's', q)
    units = re.findall(r"\b(?:days|weeks|months)\b", q)
    if len(units) > 1:
        return None
    if units:
        unit = units[0]
        q = re.sub(rf"[, ]+\(?(?:(?:expressed |measured )?in |number of )?{unit}\)?$", "", q)
        q = re.sub(rf"^in {unit},? ", "", q)
        q = re.sub(rf"^(?:how many |number of |the number of )?{unit}'? (?:of )?", "", q)
        q = re.sub(rf" in {unit}(?= (?:do|must|would|are|will) you )", "", q)
    q = re.sub(r"^(?:how (?:much|long is|long (?:of )?a)|what(?: length of)?|length of) ", "", q)
    q = re.sub(r"^(?:your |the )?(?:current |contractual |required |standard )?", "", q)
    q = re.sub(r" (?:does employer require|employer requires(?: from you)?)$", "", q)
    q = re.sub(r" (?:with |by |to |at |for )?employer$", "", q)
    q = re.sub(r" (?:(?:must|should) you|(?:do|would|will) you (?:need|have) to|are you required to|"
               r"you (?:must|(?:would |will )?(?:need|have) to|are required to)) give(?: to)?$", "", q)
    q = re.sub(r" (?:do you (?:need|require)|(?:(?:is|are|will be) )?(?:required|needed)|length|duration)$", "", q)
    if re.fullmatch(r"(?:length of )?(?:required |contractual )?notice(?: period)?", q):
        return Fact('notice', unit=units[0] if units else '')


_NUMBER = dict(zip('one two three four five six seven'.split(), '1234567'))
_PLACE = r"[a-z]+(?: [a-z]+){0,3}(?:, [a-z]{2})?"
_WEEK = r"(?:per week|a week|each week|weekly|/week)"
_INTENTS = {
    'ability': r"able to|ability to|capable of|availab(?:le|ility)(?: to| for)?|can",
    'willingness': r"(?:willing|open|prepared|willingness|openness)(?: to)?|consider|amenable to|ready to|comfortable(?: with)?",
}


def _mobility(q: str) -> Fact | None:
    q = re.sub(r"^(?:willing|open) to (?:working|work) ", "willing to work ", q)
    q = re.sub(r"^(?:able|available) to (?:attend|work out of) (?:the |our )?office", "able to work onsite", q)
    q = re.sub(r" (?:on )?([1-7]) days? (?:out of )?every week$", r" \1 days weekly", q)
    q = re.sub(r"^(?:would you|you would) (?:be happy to|be willing to|consider) ", "consider ", q)
    q = re.sub(r"^would you (?:relocate|move)\b", "willing to relocate", q)
    q = re.sub(r"^is (?:a )?(?:move|relocation) (?:an option|something you are open to)(?: for you)?$", "open to relocation", q)
    q = re.sub(r"^(?:have the ability to|in a position to) ", "able to ", q)
    q = re.sub(r"^(?:have the flexibility to|free to) work ", "available to work ", q)
    q = re.sub(r"^(?:willing|open) to (?:a )?change of location$", "willing to relocate", q)
    q = re.sub(r"^(willing|open) to (?:move|relocate|moving|relocating) to a new location$", r"\1 to relocate", q)
    q = re.sub(r"\b(?:move|moving|relocating)\b", "relocation", q)
    q = re.sub(r"\b(?:relocation aid|aid with relocation|help with relocation)\b", "relocation help", q)
    q = re.sub(r"\b(?:assistance|support|help) relocation$", "relocation help", q)
    q = re.sub(r"\b(?:out of|on premises at|on premises in) ", "from ", q)
    q = re.sub(r"\b(?:at the office|at our office|in the office|in our office) in ", "onsite in ", q)
    q = re.sub(r"\b(?:physically present|present) (?:at|in) ", "in ", q)
    q = re.sub(r"\b(?:once|twice) (?=a week|per week|each week|weekly)", lambda m: "1 day " if m[0].startswith("once") else "2 days ", q)
    q = re.sub(r"\b(?:days?) ?/ ?(?:wk|week)\b", "days weekly", q)
    q = re.sub(r"\b(?:on a weekly basis|every week)\b", "weekly", q)
    if re.fullmatch(r"(?:need (?:any )?)?(?:relocation (?:assistance|support|help)|"
                    r"(?:assistance|help|support) (?:with relocation|to relocate|moving))"
                    r"(?: (?:required|needed))?", q.removeprefix('is ')):
        return Fact('relocation', 'support')
    q = re.sub(r"^is relocation possible for you$", "able to relocate", q)
    q = re.sub(r"^relocation (willingness|ability)$", r"\1 to relocate", q)
    if front := re.fullmatch(rf"in ({_PLACE}), (.+)", q):
        q = _wording(front[2]) + ' in ' + front[1]
    q = re.sub(r"\b(one|two|three|four|five|six|seven) (?=days?\b)", lambda m: _NUMBER[m[1]] + ' ', q)
    q = re.sub(rf"\s*{_WEEK}\b", " weekly", q)
    q = re.sub(r"\b(?:in office|in person) (?:work )?availability", "onsite availability", q)
    q = re.sub(r"\b(?:work|working) onsite (?:at|from|in) (?:our |the )?(.+?) office\b", r"work onsite in \1", q)
    q = re.sub(r"\b(?:work|working) (?:at|in|from) (?:our |the )?office (?:located )?in ", "work onsite in ", q)
    q = re.sub(r"\b(?:work|working) (?:at|from) (?:our |the )?site\b", "work onsite", q)
    q = re.sub(r"^onsite (?:work )?(availability|willingness)\b", r"\1 to work onsite", q)
    q = re.sub(rf"^({_PLACE}) office availability\b", r"availability for onsite in \1", q)
    q = re.sub(r"^(?:how many|number of) days ", "days ", q)
    count = q.startswith('days ') and ' weekly' in q
    if count:
        q = q.replace(' weekly', '', 1)
        q = re.sub(r"^days (?:can you|you can|could you|you are able to|you are available to|are you (?:able|available) to|available(?: to)?) ", "", q)
        intent = 'count'
    else:
        for intent, prefix in _INTENTS.items():
            if m := re.match(rf"(?:{prefix}) ", q):
                q = q[m.end():]
                break
        else:
            return None
        if m := re.fullmatch(rf"(?:relocate|(?:a )?relocation)(?: to ({_PLACE}))?", q):
            return Fact('relocation', intent, place=m[1] or '')

    frequency = re.search(r" (?:for )?\(?([1-7]) days? weekly\)?(?= in |$)", q)
    if frequency:
        if count:
            return None
        q = q[:frequency.start()] + q[frequency.end():]
    q = re.sub(r"^(?:work(?:ing)?|be|come|being|coming|report(?:ing)?) ", "", q)
    q = re.sub(r"^(?:in person|in office|in an office|at an office|(?:in|from|at|into|to) (?:our|the|an) office)\b", "onsite", q)
    q = re.sub(rf"^(?:in|from|at|into|to) (?:the |our )?({_PLACE}) office$", r"onsite in \1", q)
    if m := re.fullmatch(rf"onsite(?: work)?(?: in ({_PLACE}))?", q):
        return Fact('onsite', intent, place=m[1] or '', frequency=frequency[1] if frequency else '')


def _offers(q: str) -> Fact | None:
    q = re.sub(r"\boffers? of employment\b", "job offers", q)
    q = re.sub(r"^in receipt of ", "have ", q)
    q = re.sub(r"\bdates? (?:by|before) which you (?:must|need to|have to) respond to ", "deadlines for ", q)
    q = re.sub(r"\b(?:other|competing|pending) (?:job )?offer(?:s)? (?:that )?(?:require|requiring) (?:a|your) (?:decision|response)$", "offer", q)
    q = re.sub(r"\b(?:time limits?|deadlines?) (?:associated with|related to|attached to|tied to) ", "deadline for ", q)
    if 'deadline' not in q and re.search(r"\b(?:upcoming|coming up)\b", q):
        return None
    q = re.sub(r"\b(?:other |competing )?(?:job |employment )?offer decisions? pending$", "pending offer", q)
    q = re.sub(r"\boffers? (?:for which|that|where) you (?:have|need) to (?:respond|decide) by (?:a )?(?:certain |specific )?date$", "offer deadline", q)
    q = re.sub(r"\b(?:by when|when by|by which date|on what date) ", "when ", q)
    q = re.sub(r"\b(?:make (?:a|your) decision (?:about|on|regarding)|decide (?:on|about)|"
               r"give (?:a|your) (?:decision|answer|response) (?:on|to)|reply to|accept or decline) ", "respond to ", q)
    q = re.sub(r"\b(?:decision|response|acceptance|reply) deadlines?\b", "deadline", q)
    q = re.sub(r"\bdeadlines? (?:to respond to|for responding to|to accept) ", "deadline for ", q)
    q = re.sub(r"\b(?:awaiting|pending|waiting for) (?:your|a) (?:decision|response|reply)$", "pending", q)
    q = re.sub(r"\b(?:have|holding) (?:any )?(?:other )?(?:pending )?decisions? (?:to make )?on (?:any )?offers?$", "have offer", q)
    q = re.sub(r"\b(?:have|holding) (?:any )?(?:other )?(?:job )?offers? (?:to consider|to decide on)$", "have offer", q)
    q = re.sub(r"\b(?:due dates?|expiry dates?|expiration dates?)\b", "deadline", q)
    q = re.sub(r" (?:that )?we (?:should|need to) (?:know about|be aware of)$", "", q)
    q = re.sub(r"\b(?:upcoming|other|competing|outstanding|pending|active|current|existing|job|employment|open|external) "
               r"(?=(?:\w+ ){0,3}offers?\b)", "", q)
    q = re.sub(r"\b(?:your |the )?offers?\b", "offer", q)
    q = re.sub(r"\b(?:expiration date|expiry date|deadlines?(?: date)?)\b", "deadline", q)
    q = re.sub(r"deadline (?:for|on|from|with|of) (?:any )?offer", "offer deadline", q)
    q = re.sub(r" (?:in hand|(?:currently )?on the table|from other companies|from other employers|in progress|at the moment|at this time|"
               r"currently|coming up|outstanding|pending)$", "", q)
    if m := re.fullmatch(r"have you (ever )?received (?:any |an )?offer", q):
        return Fact('offers', 'ever received' if m[1] else 'received')
    if re.fullmatch(r"(?:have |holding |there )?(?:any |an )?offer", q):
        return Fact('offers', 'current')
    if re.fullmatch(r"(?:have |holding |facing |dealing with |subject to |working (?:against|with) |any |an |a |there )+offer deadline|"
                    r"do (?:any of )?offer have (?:a )?deadline", q):
        return Fact('offer deadline', 'exists')
    q = re.sub(r"^(?:(?:when|what) (?:is|are)|what's) (?:the |your )?", "", q)
    q = re.sub(r"^when (?:you (?:have|need) to|you must) ", "when must you ", q)
    q = re.sub(r"^when (?:is |are )?(?:your )?offer (?:due|set to expire)$", "offer deadline", q)
    if m := re.fullmatch(r"(earliest |next )?offer deadline", q):
        return Fact('offer deadline', m[1].strip() if m[1] else 'date')
    if re.fullmatch(r"(?:when (?:does|do) offer expire|date offer expires|offer due|"
                    r"(?:when|by what date) (?:must you|do you (?:need|have) to) "
                    r"(?:respond to|accept or decline) offer)", q):
        return Fact('offer deadline', 'date')


def _transport(q: str) -> Fact | None:
    q = re.sub(r"\bvalid licen[cs]e to drive$", "valid driving license", q)
    q = re.sub(r"\b(?:that|which) is currently valid$", "that is valid", q)
    q = re.sub(r"^there a car (?:that )?you own$|^own your own car$", "own a car", q)
    q = re.sub(r"^have (?:any )?access to (?:the use of )?a car$", "have access to a car", q)
    q = re.sub(r"^is there a car (?:that )?you can use$", "have access to a car", q)
    q = re.sub(r"^have (?:your )?own car$", "own a car", q)
    q = re.sub(r"^have (?:a )?car available (?:for your use|to use)$", "have access to a car", q)
    q = re.sub(r"\b(?:currently valid|current|unexpired) (?=(?:driver|driving))", "valid ", q)
    q = re.sub(r"\b(?:personally own|have ownership of) ", "own ", q)
    q = re.sub(r"^have the ability to ", "able to ", q)
    q = re.sub(r"^(?:capable of driving|able to operate a car)$", "able to drive", q)
    q = re.sub(r"^have a car (?:that )?you can (?:use|access)$", "have access to a car", q)
    q = re.sub(r"^have (?:the )?use of a car$", "have access to a car", q)
    q = re.sub(r"^have a (.+ license) (?:that is |which is )?valid$", r"have a valid \1", q)
    q, driving_license = re.subn(r"\b(?:driver'?s?|driving) license\b", "license", q)
    if 'license' in q and not driving_license:
        return None
    if q == 'is your license valid':
        return Fact('license', 'valid')
    if m := re.fullmatch(r"(?:(?:have|have you got|hold|possess|in possession of|the holder of) (?:a )?)?"
                         r"(valid )?license", q):
        return Fact('license', 'valid' if m[1] else 'held')
    if re.fullmatch(r"(?:able to|know how to|ability to) drive(?: a car)?|driving ability", q):
        return Fact('driving', 'ability')
    if q in ('drive', 'drive a car'):
        return Fact('driving', 'practice')
    if re.fullmatch(r"have (?:access to |a )?reliable transportation", q):
        return Fact('transportation', 'reliable')
    if not (m := re.search(r"\b(?:personal )?(car|vehicle)\b", q)):
        return None
    noun = m[0]
    q = q[:m.start()] + 'car' + q[m.end():]
    q = q.replace('have you got ', 'have ')
    if q in ('own a car', 'have your own car', 'have a car of your own', 'the owner of a car',
             'a car owner', 'car owner', 'car ownership', 'is a car owned by you'):
        return Fact(noun, 'ownership')
    if q == 'have a car':
        return Fact(noun, 'possession')
    if re.fullmatch(r"(?:have )?(?:regular |reliable )?access to a car|car access|able to access a car|"
                    r"(?:is|have) a car available (?:to you|for you to use)", q):
        qualifier = re.search(r"regular|reliable", q)
        return Fact(noun, qualifier[0] + ' access' if qualifier else 'access')


def _gre(q: str) -> Fact | None:
    q = re.sub(r"\b(?:previously|already) (?=taken|sat|written|completed)", "", q)
    q = re.sub(r" (?:in the past|before)$", "", q) if 'score' not in q else q
    q = re.sub(r"\bgraduate record exam(?:inations?)?\b(?: \(gre\))?", "gre", q)
    q = re.sub(r"\b(?:the |your )?gre(?: exam| test)?\b", "gre", q)
    q = re.sub(r"^has gre (ever )?been (\w+) by you$", r"\1\2 gre", q)
    if re.fullmatch(r"(?:have you |have )?(?:ever )?(?:taken|sat(?: for)?|written|completed) gre|"
                    r"did you (?:ever )?(?:take|sit(?: for)?|complete|write) gre|gre (?:taken|completed)", q):
        return Fact('GRE', 'taken')
    q = re.sub(r"^what (?:was|were) (?:your |the )?", "", q)
    q = re.sub(r"\b(?:total|overall|combined) ", "", q)
    q = re.sub(r"^score (?:that )?you (?:have )?(?:got|received|earned|achieved|obtained) ", "score ", q)
    q = re.sub(r"^gre (?:exam |test )?result$", "gre score", q)
    if q == 'gre scores':
        return Fact('GRE', 'scores')
    if m := re.fullmatch(r"gre (verbal|quantitative|analytical writing)(?: reasoning)? score", q):
        return Fact('GRE', m[1])
    q = re.sub(r"^(?:what score did you (?:get|receive|earn|achieve|obtain)|"
               r"(?:what|how) did you (?:score|get|earn)|score (?:received|earned|obtained)) ", "score ", q)
    if q in ('gre score', 'score on gre', 'score for gre'):
        return Fact('GRE', 'score')


def _education(q: str) -> Fact | None:
    q = re.sub(r" (?:on a full time basis|as a full time student)$", " full time", q)
    q = re.sub(r"^(?:what|which) is (?:your |the )?highest ", "highest ", q)
    q = re.sub(r"^highest (.+?) (?:that )?(?:you have|you) (?:successfully )?(?:earned|completed|attained|received|obtained)$", r"highest \1", q)
    q = re.sub(r"^highest (?:level of )?(?:formal )?education (?:you have |you )?(?:successfully )?finished$", "highest education", q)
    q = re.sub(r"\b(?:highest completed level|highest level completed) of ", "highest level of ", q)
    q = re.sub(r"\b(?:level of educational attainment|level of formal schooling)\b", "level of education", q)
    q = re.sub(r"^(?:what|which) is the highest ", "highest ", q)
    q = re.sub(r"^enrolled full time (?:in|at) (?:a )?school$", "studying full time", q)
    q = re.sub(r"\b(?:schooling|formal education|academic education)\b", "education", q)
    q = re.sub(r"\b(?:most advanced|top) ", "highest ", q)
    q = re.sub(r"\b(?:finished|successfully completed)\b", "completed", q)
    q = re.sub(r"\b(?:thus far|so far|as of today)\b", "to date", q)
    q = re.sub(r"^(?:what|which) level of education (?:have you|you have) completed$", "highest education", q)
    q = re.sub(r"^highest level of completed education$", "highest education", q)
    q = re.sub(r"^(?:enrolled in|attending|in) school full time$", "studying full time", q)
    if not q.startswith(("highest ", "which degree ", "what level ")):
        return _enrollment(q)
    q = q.removesuffix(" to date")
    q = re.sub(r" (?:that )?(?:you (?:have )?)?(?:completed|attained|achieved|reached|earned|"
               r"obtained|received|conferred|awarded|held|hold)(?: to you)?$", "", q)
    q = re.sub(r"^which degree is the highest$", "highest degree", q)
    q = re.sub(r"^what (.+) have you completed at the highest level$", r"highest \1", q)
    q = re.sub(r"\b(?:completed|academic) ", "", q)
    if q in ('highest degree', 'highest educational degree'):
        return Fact('degree', 'highest')
    if q in ('highest level of education', 'highest education level', 'highest educational level',
             'highest educational attainment', 'highest education'):
        return Fact('education', 'highest')


def _enrollment(q: str) -> Fact | None:
    if m := re.fullmatch(r"(?:enrolled in|pursuing) (?:a )?(full time )?degree (?:program|course)", q):
        return Fact('degree enrollment', 'full time' if m[1] else '')
    q = re.sub(r"^(?:enrolled (?:in|as)|in|pursuing|attending) (?:a )?", "", q)
    q = re.sub(r"^enrolled full time in (?:an? )?education", "full time education", q)
    if re.fullmatch(r"(?:a )?full time (?:student|education(?: program)?)(?: status)?|"
                    r"(?:study|studying|enrolled|education) full time", q):
        return Fact('education', 'full time')


def _adjustments(q: str) -> Fact | None:
    q = re.sub(r"\b(?:to attend|to participate in) an interview$", " for the interview", q)
    q = re.sub(r" (?:to (?:enable|allow) you to|in order to|to) (?:participate|take part) in ", " during ", q)
    q = re.sub(r"\b(?:accessibility|access) (?:related )?(?:adjustments?|accommodations?)\b", "adjustment", q)
    q = re.sub(r"\b(?:accessibility|access) (?:support|assistance|needs?|requirements?|arrangements?)\b", "adjustment", q)
    q = re.sub(r"\b(?:reasonable |accessibility |special )?(?:adjustments?|accommodations?)\b", "adjustment", q)
    q = q.replace("adjustment or adjustment", "adjustment")
    q = re.sub(r"\b(?:interviews?|interviewing)\b", "interview", q)
    q = re.sub(r"\b(?:hiring|recruiting|selection)\b", "recruitment", q)
    q = re.sub(r"\b(interview|recruitment|application)(?: process| stage)?\b", r"\1", q)
    q = re.sub(r"\b(?:at any (?:point|stage) (?:of|in|during)|as part of|in order to participate in|"
               r"to participate fully in|to attend|while|through) ", "during ", q)
    q = re.sub(r"^(?:during|for|in|throughout) (?:the |our |your )?(interview|recruitment|application),? (.+)$",
               lambda m: _wording(m[2]) + ' during ' + m[1], q)
    q = re.sub(r"\b(?:that )?we (?:should|need to|can|could) (?:provide|make)(?: for you)?\b", "needed", q)
    q = re.sub(r"\b(?:needed|required) (?:by|for) you\b", "needed", q)
    q = re.sub(r"^have (?:any )?need for ", "need ", q)
    q = re.sub(r"^need (?:any )?(?:kind|type|form) of ", "need ", q)
    stage = re.search(r"\b(interview|recruitment|application)\b", q)
    if stage:
        q = re.sub(rf" (?:to be made )?(?:(?:to help you )?(?:to )?(?:take part|participate) in|"
                   rf"to complete|for|during|throughout|to|in|when) (?:the |your |an |our )?{stage[1]}$", "", q)
        q = q.replace(stage[1] + ' adjustment', 'adjustment')
    q = re.sub(r"^(?:are|is|there|will there be|would there be|will|would) ", "", q)
    q = re.sub(r" (?:(?:be )?(?:needed|required|necessary)|(?:that )?you (?:need|require))$", "", q)
    if re.fullmatch(r"(?:(?:need|have) (?:us to make )?)?(?:any |an? |some )?adjustment", q):
        return Fact('adjustments', stage=stage[1] if stage else '')


RESIDENCE_COMPONENTS = {
    'city_state': ('city', 'state'),
    'state_country': ('state', 'country'),
    'city_country': ('city', 'country'),
    'city_state_country': ('city', 'state', 'country'),
}

_RESIDENCE = {
    'city': 'city', 'state': 'state', 'country': 'country',
    'state, province, or region': 'state',
    'city and state': 'city_state', 'city, state': 'city_state',
    'city and country': 'city_country', 'city, country': 'city_country',
    'state and country': 'state_country', 'state, country': 'state_country',
    'city, state and country': 'city_state_country', 'city, state, country': 'city_state_country',
    'city, state, and country': 'city_state_country',
}


@lru_cache(maxsize=4096)
def residence_key(label: str) -> str | None:
    q = _wording(label)
    if re.fullmatch(
            r'where do you (?:currently )?(?:live|reside)\? (?:please )?(?:enter|provide) '
            r'(?:your )?city, state(?:/province(?:/region)?)?(?: \(if applicable\))?, (?:and )?country', q):
        return 'city_state_country'
    q = re.sub(r'\? if your state is not on the list above,? then it is not a state we currently hire in$', '', q)
    q = re.sub(r'^where do i (currently )?(live|reside)$',
               lambda m: 'where do you ' + (m[1] or '') + m[2], q)
    if q == 'where you are located':
        q = 'where are you located'
    q = re.sub(r'\bcity ?/ ?state\b', 'city and state', q)
    if residence := _residence(q):
        return residence.intent
    contact = _CONTACT_KEYS.get(q)
    if contact and contact.intent in ('city', 'state', 'country', 'location'):
        return contact.intent


def _residence(q: str) -> Fact | None:
    if re.fullmatch(r'where (?:do you (?:currently )?(?:live|reside)|'
                    r'are you (?:currently )?(?:living|residing|located|based))', q):
        return Fact('contact', 'location')
    q = re.sub(r"\s*&\s*", " and ", q)
    q = re.sub(r"^(?:what|which|in what|in which) (.+?) (?:do you (?:currently )?(?:live|reside)|"
               r"are you (?:currently )?(?:living|residing|based|located))(?: in)?$", r"current \1", q)
    q = re.sub(r"^(?:where (?:are you (?:currently )?(?:based|located|living|residing)|"
               r"do you (?:currently )?(?:live|reside))|(?:current )?location)\??[, ]+\((.+)\)$", r"current \1", q)
    q = re.sub(r"^(?:current )?(.+) (?:of (?:current )?residence|(?:where |in which |that )?you (?:currently )?"
               r"(?:live|reside)(?: in)?)$", r"current \1", q)
    if key := _RESIDENCE.get(q.removeprefix('current ')):
        return Fact('contact', key)


def _personal(q: str) -> Fact | None:
    if match := re.fullmatch(r"(?:a )?(?:(?:link|url|hyperlink) (?:to|for|of) (?:your )?)?"
                             r"(github|linkedin|portfolio|personal website)(?: profile| page)?"
                             r"(?: \(?(?:profile )?(?:link|url)\)?)?", q):
        if match[1] == 'linkedin':
            return Fact('linkedin')
        return Fact('contact', {'github': 'github_url', 'portfolio': 'portfolio_url',
                                'personal website': 'website'}[match[1]])
    if re.fullmatch(r"(?:what is )?(?:the )?(?:earliest|soonest|first available) (?:possible )?"
                    r"(?:start date|date (?:on which |that )?you (?:can|could|would be able to|are available to) "
                    r"(?:start|begin)(?: work| working| a new role)?)|"
                    r"when (?:can you |could you |(?:would you be|are you) (?:able|available) to )"
                    r"(?:start|begin)(?: work| working| a new role)?", q):
        return Fact('contact', 'start_date')
    if re.fullmatch(r"(?:name of (?:your )?)?current (?:employer|company)|"
                    r"who (?:is your current employer|do you (?:currently )?work for)", q):
        return Fact('employment', 'current_company')
    if re.fullmatch(r"current (?:job |position )?title|title at your current (?:company|employer)", q):
        return Fact('employment', 'current_title')
    if match := re.fullmatch(r"(?:familiar with|have familiarity with) "
                             r"([a-z][a-z0-9+#.]*(?: [a-z0-9+#.]+){0,3})", q):
        if not re.search(r"\b(?:not|and|or|without|never|only|other|their|our|your|this|that)\b", match[1]):
            return Fact('familiarity', match[1])
    if match := re.fullmatch(r"(?:what (?:is|was) (?:your )?)?(?:(overall|cumulative|unweighted|weighted) )?"
                             r"(undergraduate|graduate|high school|college) (?:gpa|grade point average)"
                             r"(?: (?:on a |\()([0-9.]+) scale\)?)?", q):
        return Fact('GPA', match[1] or '', stage=match[2], unit=match[3] or '')


def _parse(q: str) -> Fact | None:
    if re.search(r"\b(?:not|no|never|possibly|perhaps|maybe|might|unsure|uncertain|unless|without|"
                 r"spouse|partner|dependent|manager|reference|role|position|salary|visa|authorized)\b", q):
        return None
    if 'name' in q or 'call' in q or 'addressed' in q or 'address you' in q:
        return _name(q)
    if 'linkedin' in q:
        q = re.sub(r"^where (?:can|may) (?:i|we) (?:see|view|access) (?:your )?linkedin profile$", "linkedin", q)
        q = re.sub(r"^linkedin \(profile (?:link|url)\)$", "linkedin", q)
        q = re.sub(r"^(?:where (?:can|may|should) we find|how can we find) (?:you|your profile) on linkedin$", "linkedin", q)
        q = re.sub(r"^(?:where (?:can|may) we find|where is) (?:your )?linkedin profile$", "linkedin", q)
        q = re.sub(r"\b(?:your )?profile on linkedin\b", "linkedin profile", q)
        q = re.sub(r"\b(?:direct |public |full )?(?:hyperlink|link|url|web address|website address)\b", "url", q)
        link = r"(?:link|url|web address)"
        if re.fullmatch(rf"(?:(?:a |the )?{link} (?:to|for|of) (?:your )?)?linkedin"
                        rf"(?: profile| page| account)?(?: \(?(?:profile |include |please add the )?{link}\)?)?", q):
            return Fact('linkedin')
        return None
    if re.search(r'\b(?:adjustments?|accommodations?|accessibility|access (?:needs?|requirements?))\b', q):
        return _adjustments(q)
    if 'offer' in q:
        return _offers(q)
    if _UNSAFE.search(q):
        return None
    if 'notice' in q or 'advance warning' in q or 'notification period' in q:
        return _notice(q)
    if re.search(r"\b(?:gre|graduate record)\b", q):
        return _gre(q)
    if re.search(r"\b(?:education|educational|schooling|school|degree|student|study|studying|enrolled)\b", q):
        return _education(q)
    if re.search(r"\b(?:license|drive|driving|car|vehicle|transportation)\b", q):
        return _transport(q)
    return _mobility(q)


_CONTACT = {
    'email': ('contact email', 'contact email address', 'email', 'email address', 'e mail', 'e mail address'),
    'phone': ('contact phone number', 'phone', 'phone number', 'telephone number', 'contact number',
              'phone / whatsapp', 'phone/whatsapp'),
    'mobile': ('mobile number', 'cell phone number', 'mobile phone number', 'cell number'),
    'first_name': ('first name', 'given name'),
    'last_name': ('last name', 'family name', 'surname'),
    'full': ('full name', 'name in full'),
    'city': ('what city do you reside in', 'what city do you currently reside in', 'which city do you live in', 'city', 'current city', 'city of residence', 'what city do you live in',
             'what city do you currently live in', 'what city are you based in'),
    'country': ('country of residence', 'country you currently live in', 'country where you currently live', 'current country of residence', 'what country do you live in',
                'what country do you currently reside in', 'country where you reside'),
    'location': ('where do you live', 'where do you reside', 'where are you currently residing', 'location', 'current location', 'where are you based', 'where are you currently based',
                 'where are you located', 'where are you currently located', 'where do you currently live'),
    'github_url': ('link to your github profile', 'url of your github profile', 'github profile link', 'github', 'github profile', 'github profile url', 'github link', 'github url'),
    'portfolio_url': ('link to portfolio', 'portfolio website', 'portfolio website url', 'portfolio', 'portfolio url', 'link to your portfolio', 'portfolio link'),
    'website': ('personal site', 'personal website link', 'personal website', 'personal website url', 'link to your personal website'),
    'street_address': ('address line 1', 'street address', 'street address line 1'),
    'state': ('current state of residence', 'state of residence', 'what state do you currently reside in'),
    'postal_code': ('zip', 'zip code', 'postal code', 'zip/postal code', 'zipcode', 'zip code of your primary residence'),
    'start_date': ('earliest date you can start', 'earliest date you could start', 'earliest start date', 'earliest possible start date', 'earliest available start date',
              'when can you start', 'when would you be available to start', 'when are you available to start'),
}
_CONTACT_KEYS = {phrase: Fact('contact', key) for key, phrases in _CONTACT.items() for phrase in phrases}


@lru_cache(maxsize=4096)
def question_family(label: str) -> Fact | None:
    if len(label) > 600:
        return None
    if key := residence_key(label):
        return Fact('contact', key)
    if re.search(r"\b(?:not|never|without|except|unless|former|previous employer)\b", label, re.I):
        return None
    q = _wording(label)
    if re.search(r"\b(?:from|with|at|by|for) (?:us|our|this)\b", q) and 'offer' in q:
        return None
    if re.search(r"\b(?:accommodations?|adjustments?)\b", q) and re.search(
            r"\byou (?:please )?(?:provide|make|offer)\b", normalize(label)):
        return None
    return _CONTACT_KEYS.get(q) or _personal(q) or _parse(q)


def family_matches(question: str, answers: Mapping[str, str]) -> list[str]:
    """Semantic slots constrain recall. Lexical overlap ranks citations, never truth."""
    if not answers:
        return []
    identity = question_family(question)
    target = normalize(question)
    matches = [label for label, value in answers.items() if value.strip() and (
        normalize(label) == target or identity and question_family(label) == identity)]
    tokens = set(target.split())
    return sorted(matches, key=lambda label: (
        normalize(label) != target, -len(tokens.intersection(normalize(label).split())), label))


def confirmed_question(question: str, answers: Mapping[str, str]) -> str | None:
    matches = family_matches(question, answers)
    if len({answers[label].strip() for label in matches}) == 1:
        return matches[0]
    return None

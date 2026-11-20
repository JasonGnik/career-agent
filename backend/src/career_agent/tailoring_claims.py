"""Parse a small qualification grammar into predicates and ordered, labeled arguments.

Unknown words are retained. The matcher can therefore reject an unfamiliar noun, acronym
or symbol instead of losing it during tokenization. Ambiguous prose needs literal evidence.
"""
import re
from dataclasses import dataclass, field, replace
from decimal import Decimal

from .tailoring_actions import (CALENDAR, COLLABORATOR, FREQUENCIES, PERIODS, TRAILING_FREQ,
                               action_frame, calendar_name, period_name, temporal_event)
from .tailoring_grammar import (COORDINATE, DEPENDENT, FINITE, INSTRUMENT_USE, NOMINAL_ACTION, NOMINAL_RESULT,
                               PERSONNEL, PREPOSITION, REPORTED, SUBJECT,
                               UNKNOWN_PAST, causal_pair, first_person_action, fronted_arguments,
                               passive_action, strip_stylistic_prefix)
from .tailoring_keywords import TOOLS
from .tailoring_phrases import normalize_arguments
from .tailoring_vocabulary import (CANONICAL, CREDENTIALS, DIRECTION, HYPERNYMS, NOMINAL_WORK,
                                  GERUNDS, INFINITIVES, SCOPE_LEVELS, SCOPE_WORDS, SENIORITY, WORK_TOOLS, phrase_pattern)

SCOPE = {verb: level for level, verbs in enumerate(SCOPE_LEVELS, 1) for verb in verbs}
MONTH = (r'(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|'
         r'Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)')
UNIT = r'(?:%|percentage points?\b|percent\b|per cent\b|pct\b|dollars?\b|USD\b|times\b|x\b|seconds?\b|minutes?\b|(?:sec|min|hr|wk|yr)s?\b|hours?\b|days?\b|weeks?\b|months?\b|years?\b|users?\b|people\b|employees?\b)'
BOUNDS = (r'no fewer than|no more than|at least|at most|more than|over|nearly|almost|about|'
          r'around|roughly|approximately|up to|under|less than|fewer than')
NUMBER = re.compile(
    rf'(?<!\w)(?:(?P<bound>{BOUNDS})\s+)?'
    r'(?P<currency>[$€£]|USD(?=\s*\d))?\s*(?P<amount>\d{1,3}(?:,\d{3})+|\d+)(?P<decimal>\.\d+)?'
    r'(?:(?P<suffix>[km])(?![a-z])|\s*(?P<scale>million|thousand)\b)?(?P<plus>\+)?'
    rf'(?:\s*(?P<unit>{UNIT}))?(?P<unitplus>\+)?(?!\w)', re.I)
SMALL = 'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split()
TENS = 'twenty thirty forty fifty sixty seventy eighty ninety'.split()
CARDINALS = {**dict(zip(SMALL, range(20))), **dict(zip(TENS, range(20, 100, 10)))}
ONES = phrase_pattern(SMALL[1:10])
UNDER_HUNDRED = rf'(?:{phrase_pattern(TENS)})(?:[ -](?:{ONES}))?|{phrase_pattern(SMALL)}'
HUNDREDS = rf'(?:{ONES}|a) hundred(?: (?:and )?(?:{UNDER_HUNDRED}))?'
CARDINAL = rf'{HUNDREDS}|(?:{ONES}|a) dozen|{UNDER_HUNDRED}'
SPELLED = re.compile(
    rf"\b(?:(?P<wordbound>{BOUNDS}) )?(?P<cardinal>{CARDINAL})\b"
    rf"(?: (?P<wordscale>million|thousand)\b)?(?:\s+(?P<wordunit>{UNIT}))?", re.I)


def _cardinal_value(text):
    value = 0
    for word in re.split(r'[ -]', text.casefold()):
        if word in ('hundred', 'dozen'):
            value *= 100 if word == 'hundred' else 12
        elif word != 'and':
            value += 1 if word == 'a' else CARDINALS[word]
    return value


DAY_UNITS = {'second', 'minute', 'hour', 'day', 'week', 'month', 'year'}
TOOL_KEYS = {t.casefold() for t in (*TOOLS, *WORK_TOOLS)} | {
    'dbt', 'javascript framework', 'front-end', 'a/b tests', 'a/b testing', 'experimentation',
}
# Do not ignore possessives, quantifiers, negative words, conditional or causal connectives.
ARTICLES = {'a', 'an', 'the'}
QUALIFIER = re.compile(
    r"\b(?:not|no|never|without|failed|unable|lack(?:ed|s)?|if|unless|would|could|may|might|"
    r"aim(?:ed)?|planned|planning to|expected|target(?:ed)?|goal|projected|estimated|forecast|"
    r"attempted|intended|proposed|hypothetical|simulated|synthetic|sample|only|except|excluding|"
    r"helped to|instead of|rather than|on behalf of)\b|n['’]t\b", re.I)
# These preserve the conditions of the source even when its object and metric also appear
# elsewhere. A sentence containing one can still be repeated verbatim.
RESTRICTIVE = re.compile(r"\b(?:not|never|failed to|if|unless|would|could|may|might|expected to|"
                         r"aimed to|planned to|attempted to|intended to|projected to|instead of|"
                         r"rather than)\b|n['’]t\b", re.I)

PHRASES = {*CANONICAL, *SCOPE_WORDS, *TOOL_KEYS, *(t for pair in HYPERNYMS for t in pair)}
# Phrase boundaries are significant: C, C++ and C# are different technologies.
LEX = re.compile(
    rf'(?P<date>\b{MONTH}\s+(?:19|20)\d{{2}}\b)|(?P<number>{NUMBER.pattern})|(?P<spell>{SPELLED.pattern})'
    rf'|(?P<phrase>(?<![\w+#])(?:{phrase_pattern(PHRASES)})(?![\w+#]))'
    r"|(?P<word>[^\W\d_][\w]*(?:[’'-][\w]+)*(?:\+\+|#)?)|(?P<symbol>[^\s])", re.I)
NAMES = re.compile(r"\b[A-Z][\w'-]*(?:\s+(?:[A-Z][\w'-]*)){1,}\b")


@dataclass(frozen=True)
class Measure:
    value: Decimal
    unit: str
    bound: str


@dataclass(frozen=True)
class Claim:
    kind: str
    text: str
    key: str
    measure: Measure | None = None


@dataclass(frozen=True)
class Argument:
    relation: str
    claims: tuple[Claim, ...]
    preposition: str = field(default='', compare=False)


@dataclass(frozen=True)
class Clause:
    text: str
    predicate: Claim | None
    arguments: tuple[Argument, ...]
    passive: bool = False
    result: 'Clause | None' = None
    effort: bool = False


def _number(match):
    text = match[0].strip()
    if match['spell']:
        digits = str(_cardinal_value(match['cardinal']))
    else:
        digits = match['amount'].replace(',', '') + (match['decimal'] or '')
    # Provider proposals are bounded in characters, but Decimal arithmetic still has a
    # precision limit. Long identifiers or implausible quantities must match verbatim.
    if len(digits) > 18:
        return Claim('unparsed number', text, text)
    value = Decimal(digits)
    scale = (match['scale'] or match['suffix'] or match['wordscale'] or '').lower()
    value *= {'million': 10**6, 'm': 10**6, 'k': 1000, 'thousand': 1000}.get(scale, 1)
    unit = (match['unit'] or match['wordunit'] or '').lower().removesuffix('s')
    unit = {'percent': '%', 'per cent': '%', 'pct': '%', 'dollar': '$', 'time': 'x',
            'sec': 'second', 'min': 'minute', 'hr': 'hour', 'wk': 'week', 'yr': 'year'}.get(unit, unit)
    unit = (match['currency'] or '').lower() + unit
    bound = (match['bound'] or match['wordbound'] or '').lower()
    if match['plus'] or match['unitplus']:
        bound = 'at least' if not bound else bound + '+'
    bound = {'more than': 'over', 'no fewer than': 'at least', 'no more than': 'up to',
             'at most': 'up to', 'fewer than': 'under', 'less than': 'under',
             'around': 'about', 'roughly': 'about', 'approximately': 'about'}.get(bound, bound)
    kind = 'duration' if unit in DAY_UNITS else 'metric'
    if re.fullmatch(r'(?:19|20)\d\d', text):
        kind = 'date'
    return Claim(kind, text, text.casefold(), Measure(value, unit, bound))


def _word(raw):
    key = raw.casefold()
    if key in TOOL_KEYS and (key not in {'go', 'rust', 'excel', 'react', 'sketch', 'r'} or raw[0].isupper()):
        kind = 'tool'
    elif key in SCOPE_WORDS:
        kind = 'scope'
    elif key in SENIORITY:
        kind = 'title'
    elif key in CREDENTIALS:
        kind = 'credential'
    elif key in {'not', 'no', 'never', 'without', 'failed'} or key.endswith(("n’t", "n't")):
        kind = 'polarity'
    elif raw[:1].isupper():
        kind = 'named_mention'
    else:
        kind = 'content'
    return Claim(kind, raw, CANONICAL.get(key, key))


def _claims(fragment):
    """Surface every non-article token. Preserve multiword proper names as one claim."""
    result = []
    pos = 0
    while match := LEX.search(fragment, pos):
        pos = match.end()
        if match['number'] is not None or match['spell']:
            result.append(_number(match))
        elif match['date']:
            result.append(Claim('date', match[0], match[0].casefold()))
        elif match[0] not in ARTICLES or result:
            # Only the initial determiner of a phrase is free. In 'Project A' and
            # 'The Who' the same letters are part of a name.
            name = NAMES.match(fragment, match.start())
            if name and name.end() > pos and match[0].casefold() not in TOOL_KEYS:
                words = set(name[0].casefold().split())
                kind = 'title' if words & SENIORITY else 'credential' if words & CREDENTIALS else 'named_mention'
                result.append(Claim(kind, name[0], name[0].casefold()))
                pos = name.end()
            else:
                result.append(_word(match[0]))
    return tuple(result)


ROLE_COMPLEMENTS = {'contributed': 'to', 'participated': 'in', 'assisted': 'with', 'helped': 'with'}
EXPLICIT_INSTRUMENT = {'using', 'utilizing', 'leveraging', 'by using', 'by utilizing', 'by leveraging', 'via'}
def _tool_list(items):
    # Keep each conjunct in the instrument argument. A disjunction doesn't
    # establish use of either tool alone, and a person can supply different agency.
    return (bool(items) and len(items) % 2 == 1 and all(c.kind == 'tool' for c in items[::2])
            and all(c.key == 'and' for c in items[1::2]))


ASSOCIATIVE = {'collaborated', 'communicated', 'consulted', 'coordinated', 'met',
               'negotiated', 'partnered', 'worked'}


def _arguments(prep, fragment, predicate):
    surface_prep = prep
    if prep in {'after', 'before', 'while', 'when'} and (event := temporal_event(fragment)):
        return [Argument(prep + ' action', _claims(event))]
    if prep == 'cadence':
        return [Argument('cadence', (Claim('frequency', fragment, period_name(fragment)),))]
    if prep in {'in', 'during', 'on'} and CALENDAR.fullmatch(fragment):
        return [Argument('calendar', (Claim('date', fragment, calendar_name(fragment)),))]
    if prep == 'collaborator' or re.fullmatch(COLLABORATOR, prep):
        return [Argument('with', _claims(fragment))]
    if prep == 'on' and (freq := re.fullmatch(r'(?:an? )?(\w+) basis', fragment, re.I)):
        if freq[1].casefold() in FREQUENCIES:
            return _arguments('cadence', freq[1], predicate)
    claims = _claims(fragment)
    if prep in EXPLICIT_INSTRUMENT or (prep in {'with', 'through', 'in'} and
                                       predicate not in ASSOCIATIVE and _tool_list(claims)):
        prep = 'instrument'
        if _tool_list(claims):
            return [Argument(prep, (tool,), surface_prep) for tool in claims[::2]]
    # A rate has a denominator. Preserve it as one measurement qualifier rather
    # than treating "weekly" as a dispensable style word after a number.
    if any(c.measure for c in claims):
        period, start = None, len(claims) - 1
        if claims[-1].key in FREQUENCIES:
            period = FREQUENCIES[claims[-1].key]
        elif (len(claims) >= 3 and claims[-2].key in {'per', 'each', 'every', 'a', 'an', '/'}
              and claims[-1].key in PERIODS):
            start -= 1
            period = claims[-1].key
        if period and start > 0:
            claims = (*claims[:start], Claim('rate', ' '.join(c.text for c in claims[start:]), 'per ' + period))
    if prep == 'object' and not any(c.measure for c in claims):
        if freq := TRAILING_FREQ.fullmatch(fragment):
            primary, cadence = freq.groups()
            return [Argument(prep, _claims(primary)), *_arguments('cadence', cadence, predicate)]
    return [Argument(prep, claims, surface_prep)]


def _method_key(items):
    return tuple((c.kind, c.key) for c in items)


@dataclass
class _SourceGrammar:
    """Grammatical readings licensed only while checking this single cited observation."""
    methods: set
    predicates: set

    def finite(self, base):
        if base in INFINITIVES:
            return INFINITIVES[base]
        # An unfamiliar infinitive may only name a finite verb literally present
        # in the source, e.g. "to stencil" versus "stenciled"/"stencilled".
        forms = {base + 'd', base + 'ed', base + base[-1] + 'ed'}
        if base.endswith('y'):
            forms.add(base[:-1] + 'ied')
        matches = self.predicates & forms
        return next(iter(matches)) if len(matches) == 1 else None


def _source_grammar(evidence):
    grammar = _SourceGrammar(set(), set())
    for event in evidence:
        for action in (event, event.result):
            if not action or not action.predicate:
                continue
            grammar.predicates.add(action.predicate.key)
            for arg in action.arguments:
                if arg.relation != 'instrument':
                    continue
                words = ' '.join(c.text for c in arg.claims)
                if (not PERSONNEL.search(words) and not QUALIFIER.search(words)
                        and not any(c.key in {'and', 'or', 'but', 'I', 'me', 'him', 'her', 'them', 'our',
                                              'their', 'my', 'us', 'person', 'people', 'intern', 'friend'}
                                    for c in arg.claims)
                        and any(c.kind == 'content' for c in arg.claims)):
                    grammar.methods.add(_method_key(arg.claims))
    return grammar


def _prepositional_arguments(body, predicate):
    """Parse a fronted or trailing phrase with exactly the same attachment rules."""
    # In "by over 30%" the bound belongs to the numeric value. "About the
    # campaign" is a topical preposition; "about 30 campaigns" is a quantity.
    phrases = []
    relation, start = 'object', 0
    body = ' ' + body
    for match in PREPOSITION.finditer(body):
        prep = match[1].casefold()
        if prep == 'in order to':
            prep = 'to'
        if prep in {'over', 'under', 'about', 'around'} and LEX.match(body, match.start(1))['number']:
            continue
        if prep in {'over', 'under', 'about', 'around'} and SPELLED.match(body, match.start(1)):
            continue
        if fragment := body[start:match.start()].strip():
            phrases.append((relation, fragment))
        relation, start = prep, match.end()
    if fragment := body[start:].strip():
        phrases.append((relation, fragment))
    result = []
    for i, (prep, words) in enumerate(phrases):
        subordinate = (prep == 'to' and words.split()[0].casefold() in INFINITIVES
                       or prep in {'after', 'before', 'while', 'when'} and temporal_event(words))
        # "for nurses to review in the clinic" names who reviews and where.
        # Keep that embedded action as part of the beneficiary phrase.
        remaining = phrases[i + 1:]
        beneficiary = (prep == 'for' and remaining and (
            remaining[0][0] == 'to' and remaining[0][1].split()[0].casefold() in INFINITIVES
            or any(w.casefold() in GERUNDS for w in words.split())
        ))
        if predicate not in {'led', 'managed', 'directed', 'supervised', 'coached', 'mentored', 'headed'} and (subordinate or beneficiary):
            words = ' '.join([words, *(f'{relation} {value}' for relation, value in remaining)])
            result.extend(_arguments(prep, words, predicate))
            break
        result.extend(_arguments(prep, words, predicate))
    return result


def _literal(text):
    return Clause(text, None, (Argument('literal', _claims(text.removesuffix('.'))),))


def _method_action(method, grammar):
    tool, relation, task = method.groups()
    items = _claims(tool)
    # Do not convert "used assistants to compile" into a personal accomplishment.
    if not (_tool_list(items) or _method_key(items) in grammar.methods):
        return None
    word, _, patient = task.partition(' ')
    if relation.casefold() != 'for':
        verb = grammar.finite(word.casefold())
        return (verb + ' ' + patient, tool) if verb else None
    # A nominal task can describe how an instrument was used. A desired
    # outcome ("for saving $1M"), however, does not establish an achieved result.
    if verb := GERUNDS.get(word.casefold()):
        if verb in NOMINAL_WORK.values() and patient:
            return verb + ' ' + patient, tool
    normalized, extra, _ = action_frame('conducted ' + task)
    if not extra and normalized.partition(' ')[0] in NOMINAL_WORK.values():
        return normalized, tool
    return None


def _clause(text, grammar):
    body = strip_stylistic_prefix(text.strip().removesuffix('.'))
    if RESTRICTIVE.search(body) or body.endswith(':'):
        return _literal(text)
    fronted, body = fronted_arguments(body)
    if subject := SUBJECT.match(body):
        inner, body = fronted_arguments(body[subject.end():])
        fronted.extend(inner)
    body, passive = passive_action(body)
    body, frame_args, effort = action_frame(body)
    fronted.extend(frame_args)
    if (method := INSTRUMENT_USE.fullmatch(body)) and (reading := _method_action(method, grammar)):
        body, tool = reading
        fronted.append(('using', tool))
        # "Used a spreadsheet to conduct an audit" contains two independent
        # grammatical changes. Check the inner action by the same rules.
        body, inner, inner_effort = action_frame(body)
        effort = effort or inner_effort
        fronted.extend(inner)
    if nominal := NOMINAL_RESULT.fullmatch(body):
        amount, change, patient = nominal.groups()
        items = _claims(amount)
        if len(items) == 1 and items[0].measure and items[0].measure.unit == '%':
            fronted.append(('by', amount))
            body = NOMINAL_ACTION[change.casefold()] + ' ' + patient
    action = FINITE.match(body)
    if action:
        raw = action.group()
        key = raw.casefold()
        kind = 'direction' if key in DIRECTION else 'scope' if key in SCOPE else 'action'
    elif action := UNKNOWN_PAST.match(body):
        # Only the same literal predicate and all of its arguments can support a
        # rephrasing of an unfamiliar past-tense action.
        raw = action.group()
        key, kind = raw.casefold(), 'literal_action'
    else:
        return _literal(text)
    predicate = Claim(kind, raw, CANONICAL.get(key, key))
    tail = body[action.end():].strip()
    if prep := ROLE_COMPLEMENTS.get(key):
        tail = re.sub(rf'^{prep}\s+', '', tail, flags=re.I)
    arguments = _prepositional_arguments(tail, key)
    if (kind == 'direction' or key == 'grew') and arguments and arguments[0].relation == 'object':
        obj = arguments[0].claims
        if len(obj) > 1 and obj[-1].measure:
            arguments[0:1] = [Argument('object', obj[:-1]), Argument('by', obj[-1:])]
    for prep, fragment in fronted:
        if prep in {'cadence', 'collaborator'}:
            arguments.extend(_arguments(prep, fragment, key))
        else:
            arguments.extend(_prepositional_arguments(f'{prep} {fragment}', key))
    # Growing a plant or a team need not mean increasing a measured quantity.
    # Only the explicit change amount licenses this directional reading.
    quantities = {a.relation: a.claims[0].measure for a in arguments
                  if len(a.claims) == 1 and a.claims[0].measure}
    start, end = quantities.get('from'), quantities.get('to')
    rises = start and end and start.unit == end.unit and not (start.bound or end.bound) and start.value < end.value
    if key == 'grew' and ('by' in quantities or rises):
        predicate = Claim('direction', raw, 'increased')
    return Clause(text, predicate, normalize_arguments(predicate, arguments), passive, effort=effort)


def _event(text, grammar):
    # A dependent or negated phrase can qualify both events. Keep ambiguous
    # constructions whole so their qualifiers and attribution survive.
    body = strip_stylistic_prefix(text.strip().removesuffix('.'))
    if pair := causal_pair(body):
        cause, result = pair
        if (not RESTRICTIVE.search(body) and not any(REPORTED.search(part) or COORDINATE.search(part)
                                                   for part in pair)):
            action, outcome = _clause(cause, grammar), _clause(result, grammar)
            if (action.predicate and action.predicate.kind != 'literal_action' and outcome.predicate
                    and not action.passive and not outcome.passive and not action.effort and not outcome.effort):
                return replace(action, result=outcome)
        return _literal(text)
    return _clause(text, grammar)


def _independent(part, final):
    body = SUBJECT.sub('', part)
    # A final explicit infinitive belongs to the last action. When a later
    # verb could still be inside an earlier purpose/relative, keep it whole.
    if final:
        purpose = re.search(rf' (?:in order to|to) (?:{phrase_pattern(INFINITIVES)})\b', body, re.I)
        if purpose and not COORDINATE.search(body[purpose.end():]):
            body = body[:purpose.start()]
    return bool(FINITE.match(body) and not DEPENDENT.search(body) and len(FINITE.findall(body)) == 1)


SHARED_WORK = {'approved', 'archived', 'assembled', 'audited', 'built', 'checked', 'collected',
               'compiled', 'created', 'designed', 'documented', 'drafted', 'edited', 'evaluated',
               'filed', 'maintained', 'organized', 'prepared', 'printed', 'processed', 'produced',
               'proofread', 'published', 'researched', 'reviewed', 'revised', 'tested', 'validated', 'wrote'}


def _shared_patient(parts, grammar):
    if len(parts) != 2 or not FINITE.fullmatch(first := SUBJECT.sub('', parts[0])) or not FINITE.match(parts[1]):
        return None
    second, _, patient = parts[1].partition(' ')
    if not patient.strip('.') or DEPENDENT.search(patient) or FINITE.search(patient):
        return None
    if prep := PREPOSITION.search(' ' + patient):
        # "Drafted and edited a memo with Word" establishes both actions on the
        # memo, but may describe only how it was edited. Never copy that tool,
        # recipient or calendar onto the first action. A measured or otherwise
        # restricted outcome cannot be projected without its own context.
        if first.casefold() not in SHARED_WORK or second.casefold() not in SHARED_WORK:
            return None
        event = _clause(parts[1], grammar)
        if (not event.predicate or not event.arguments or event.arguments[0].relation != 'object' or
                event.result or event.effort or
                any(c.measure for a in event.arguments for c in a.claims)):
            return None
        for arg in event.arguments[1:]:
            if not (arg.relation in {'calendar', 'cadence'} or
                    arg.relation == 'instrument' and all(c.kind == 'tool' for c in arg.claims)):
                return None
        patient = patient[:prep.start()].strip()
    return [parts[0] + ' ' + patient, parts[1]]


def extract_claims(text, *, evidence=()):
    """Extract complete clauses, preserving which predicate, object and metric belong together."""
    result = []
    grammar = _source_grammar(evidence)
    for sentence in re.split(r'(?<=[.!?])\s+|[;\n]+', text.strip()):
        # Coordination shares its subject only for independent finite actions. Leave
        # subordinate, quoted and qualified actions inside their original context.
        parts = COORDINATE.split(sentence)
        # Adjacent transitives can share a single explicit patient. Once another
        # preposition or actor appears its attachment can be ambiguous.
        shared = None if QUALIFIER.search(sentence) else _shared_patient(parts, grammar)
        if shared:
            parts = shared
        elif (len(parts) > 1 and (QUALIFIER.search(sentence) or any(
                not _independent(part, i == len(parts) - 1)
                # In "inspected new and used equipment", "used" modifies the
                # same noun. An explicit second subject removes the ambiguity.
                or i and re.match(r'used\b', part, re.I)
                for i, part in enumerate(parts)))):
            parts = [sentence]
        result.extend(_event(part, grammar) for part in parts if part.strip())
    return tuple(result)

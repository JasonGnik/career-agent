"""Bounded grammatical frames that keep the candidate's action and its participants intact."""
import re

from .tailoring_actions import CALENDAR, COLLABORATOR, LEADING_FREQ
from .tailoring_vocabulary import ACTIONS, DIRECTION, GERUNDS, INFINITIVES, PARTICIPLE_FORMS, phrase_pattern

ACTION_VERB = phrase_pattern(ACTIONS)
FINITE = re.compile(rf'\b(?P<verb>{ACTION_VERB})\b', re.I)
UNKNOWN_PAST = re.compile(r'[A-Za-z]+ed\b', re.I)
SUBJECT = re.compile(r'^I\s+')
STYLISTIC = re.compile(r'^(?:also,? |additionally,? |for example, |in addition, )', re.I)
INSTRUMENT_MARKERS = 'by using|by utilizing|by leveraging|using|utilizing|leveraging|via'
PLAIN_ADJUNCTS = (r'with|through|across|during|within|among|for|at(?! least| most)|in|on|after|before|while|when|'
                  r'along|against|between|beside|beyond|outside|inside|around|about|over|under|toward|towards')
ADJUNCTS = rf'{INSTRUMENT_MARKERS}|{COLLABORATOR}|{PLAIN_ADJUNCTS}'
# A comma inside 1,200 is part of a quantity, not the end of an adjunct.
FRONTED = re.compile(rf'^({ADJUNCTS})\s+((?:[^,;!?\n]|,(?=\d))+),\s*(.+)$', re.I)
PREPOSITION = re.compile(rf'\s+(in order to|{ADJUNCTS}|from|(?<!up )to|by|of|into|without)\s+', re.I)
INSTRUMENT_USE = re.compile(r'(?:used|utilized|leveraged) (.+?) (in order to|to|for) (.+)', re.I)
PURPOSE = re.compile(rf'^(?:In order to|To) ((?:{phrase_pattern(INFINITIVES)})\b[^,;!?]+),\s*(.+)$', re.I)
DATED_PREDICATE = re.compile(rf'^(in|during) ({CALENDAR.pattern}) (?=I\s|(?:{ACTION_VERB})\b)', re.I)
NOMINAL_RESULT = re.compile(r'(?:achieved|attained) (?:an? )?(.+?) (reduction|decrease|increase|growth) in (.+)', re.I)
NOMINAL_ACTION = {'reduction': 'reduced', 'decrease': 'reduced', 'increase': 'increased', 'growth': 'increased'}
MEASURED_CHANGE = re.compile(r'(.+?) (fell|rose|decreased|increased|grew|declined|dropped) '
                             r'((?:by |from |to )?(?:over |at least |nearly )?[$£€]?\d.*)', re.I)
RISING = {'rose', 'grew', 'increased'}
PASSIVE = re.compile(rf'(.+?)\s+(?:was|were)\s+({phrase_pattern(ACTIONS | PARTICIPLE_FORMS.keys())}|[a-z]+ed)\b(.*)', re.I)
# Sentence capitalization can be relaxed for common heads. Unknown names, tools and
# acronyms keep their spelling even in a passive subject (e.g. "Apple devices").
PASSIVE_COMMON = set("""
a an account ad application average budget calibration campaign case channel client code contract conversion
cost customer cycle dashboard data delivery design error feature forecast guide hour incident inventory
lead onboarding operation operator order page partner payment pipeline price process product project proposal
quarterly query recovery release report reporting request response retention revenue sale service shipment
software support system task team test ticket time training user workflow
""".split())
PASSIVE_COMMON |= {head + 's' for head in PASSIVE_COMMON} | {'queries'}
COORDINATE = re.compile(rf',?\s+and\s+(?=(?:I )?(?:{ACTION_VERB})\b)', re.I)
DEPENDENT = re.compile(
    r"\b(?:and|or|but|to|that|which|who|whose|where|when|after|before|while|as|because|including|"
    r"until|once|though|whether|how|why|what|said|claimed|reported|they|we|he|she|their|her|his)\b"
    r"|[\[(:]|['’]s\b", re.I)

# Only result verbs with an unambiguous outcome reading can reverse a causal phrase.
# The cause itself is checked as a separate finite action.
OUTCOMES = DIRECTION | {'saved', 'eliminated', 'improved', 'generated', 'grew', 'reached', 'won', 'earned', 'freed', 'avoided', 'prevented'}
RESULT_ING = phrase_pattern(g for g, past in GERUNDS.items() if past in OUTCOMES)
GERUND = phrase_pattern(set(GERUNDS) - {'using', 'utilizing', 'leveraging'})
SUFFIX_RESULT = re.compile(rf'(.+?),\s*(?:thereby )?({RESULT_ING})\s+(.+)', re.I)
SUFFIX_CAUSE = re.compile(rf'(.+?)\s+(?:by|through)\s+({GERUND})\s+(.+)', re.I)
PREFIX_CAUSE = re.compile(rf'(?:By|Through|As a result of) ({GERUND})\s+([^,]+),\s*(.+)', re.I)

RELATIVE_RESULT = re.compile(rf'(.+?),? (?:which|that) ({phrase_pattern(OUTCOMES)}) (.+)', re.I)
TRANSFORM = {'piloted', 'launched', 'deployed', 'installed', 'automated', 'built', 'created', 'developed', 'implemented', 'replaced', 'redesigned',
             'restructured', 'simplified', 'standardized', 'streamlined'}
RESULT_NOUN = re.compile(r'(.+?), (?:resulting in|leading to|yielding) (.+)', re.I)
HOURS_SAVED = re.compile(r'(.+?) (?:in )?(?:time )?sav(?:ed|ings)(.*)', re.I)
REPORTED = re.compile(r"\b(?:who|whose|which|that|said|reported|claimed|expected|believed|"
                      r"should|may|might|would|could|if|unless|plan|target|estimate)\b", re.I)
PERSONNEL = re.compile(r'\b(?:group|team|staff|contractors?|employees?|colleagues?|analysts?|engineers?|'
                       r'designers?|assistants?|salespeople|partners?|managers?|interns?|students?|participants?|'
                       r'contractors?|tutors?|operators?|coordinators?|respondents?|volunteers?)\b', re.I)


def strip_stylistic_prefix(text):
    return STYLISTIC.sub('', text, count=1)


def fronted_arguments(body):
    extras = []
    # Process the next outer adjunct independently of what came before it. Each
    # successful iteration consumes its prefix, without discarding any condition.
    while True:
        body = strip_stylistic_prefix(body)
        if purpose := PURPOSE.fullmatch(body):
            extras.append(('to', purpose[1]))
            body = purpose[2]
        elif frequency := LEADING_FREQ.fullmatch(body):
            extras.append(('cadence', frequency[1]))
            body = frequency[2]
        elif match := FRONTED.fullmatch(body):
            prep, fragment, body = match.groups()
            extras.append((prep.casefold(), fragment))
        elif dated := DATED_PREDICATE.match(body):
            extras.append((dated[1].casefold(), dated[2]))
            body = body[dated.end():]
        else:
            return extras, body


def first_person_action(text):
    """Return the complete qualification with only its grammatical 'I' removed."""
    body = strip_stylistic_prefix(text)
    _, remainder = fronted_arguments(body)
    # The grounder validates the entire 'As ...' role attribution against its
    # own role facts. Keep that phrase, just as we retain a fronted method.
    if prefix := re.match(r'^As [^,;!?\n]+, ', remainder, flags=re.I):
        remainder = remainder[prefix.end():]
    if causal := PREFIX_CAUSE.fullmatch(remainder):
        remainder = causal[3]
    match = SUBJECT.match(remainder)
    if not match:
        return None
    action = strip_stylistic_prefix(remainder[match.end():])
    _, main = fronted_arguments(action)
    if FINITE.match(main) or UNKNOWN_PAST.match(main):
        return body[:len(body) - len(remainder)] + action
    return None


def passive_action(body):
    if FINITE.match(body):
        return body, False
    voice = PASSIVE.fullmatch(body)
    if voice:
        match = voice
        patient, verb, tail = match.groups()
        verb = PARTICIPLE_FORMS.get(verb.casefold(), verb)
    elif match := MEASURED_CHANGE.fullmatch(body):
        patient, movement, amount = match.groups()
        if DEPENDENT.search(patient) or FINITE.search(patient):
            return body, False
        verb = 'increased' if movement.casefold() in RISING else 'reduced'
        tail = ' ' + amount
    else:
        return body, False
    first, space, rest = patient.partition(' ')
    if first.istitle() and (first.casefold() in PASSIVE_COMMON or first.casefold() in GERUNDS or
                            (first == 'The' and rest[:1].islower())):
        patient = first.casefold() + space + rest
    # An explicit 'by me' reconciles the subject of the passive with the resume's
    # implicit candidate. A named team, pronoun or contractor remains an argument.
    personal = voice and re.search(r'\s+by me(?=\s+(?:using|with|for|in|on|from|to|during|across)\b|$)', tail, re.I)
    if personal:
        tail = tail[:personal.start()] + tail[personal.end():]
    return verb + ' ' + patient + tail, not personal


def causal_pair(body):
    """Return cause and outcome together. Independent clauses have no causal edge."""
    if match := RELATIVE_RESULT.fullmatch(body):
        cause, verb, outcome = match.groups()
        # A cited process built by the candidate can produce a result. Merely
        # reviewing a tool which saved money cannot transfer its savings.
        if SUBJECT.sub('', cause).partition(' ')[0].casefold() in TRANSFORM and not PERSONNEL.search(cause):
            return cause, verb + ' ' + outcome
    if match := RESULT_NOUN.fullmatch(body):
        cause, nominal = match.groups()
        if NOMINAL_RESULT.fullmatch('achieved ' + nominal):
            return cause, 'achieved ' + nominal
        if saved := HOURS_SAVED.fullmatch(nominal):
            return cause, 'saved ' + saved[1] + saved[2]
    if match := SUFFIX_RESULT.fullmatch(body):
        cause, gerund, result = match.groups()
        return cause, GERUNDS[gerund.casefold()] + ' ' + result
    if match := PREFIX_CAUSE.fullmatch(body):
        gerund, cause, result = match.groups()
    elif match := SUFFIX_CAUSE.fullmatch(body):
        result, gerund, cause = match.groups()
    else:
        return None
    first = SUBJECT.sub('', result).partition(' ')[0].casefold()
    if first in OUTCOMES:
        return GERUNDS[gerund.casefold()] + ' ' + cause, result
    return None

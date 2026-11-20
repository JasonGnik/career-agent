"""Small predicate frames whose arguments survive a change in grammatical voice."""
import re

from .tailoring_vocabulary import (
    ACTIONS, GERUNDS, INFINITIVES, NOMINAL_WORK, PHRASAL_ACTIONS, phrase_pattern,
)

FREQUENCIES = {
    'daily': 'day', 'weekly': 'week', 'monthly': 'month', 'quarterly': 'quarter',
    'annual': 'year', 'annually': 'year', 'yearly': 'year', 'hourly': 'hour',
}
PERIODS = frozenset(FREQUENCIES.values())
FREQ = phrase_pattern(FREQUENCIES)
PERIOD = phrase_pattern(PERIODS)
PHRASAL = re.compile(rf'^({phrase_pattern(PHRASAL_ACTIONS)})\b', re.I)
LIGHT_VERB = re.compile(
    rf'(?:conducted|performed|carried out|undertook|completed|ran) (?:an? |the )?'
    rf'(?:(?P<freq>{FREQ}) )?'
    rf'(?P<noun>{phrase_pattern(k[0] for k in NOMINAL_WORK)}) (?P<prep>of|on|into|with) (?P<object>.+)', re.I)
COLLABORATOR = r'in partnership with|in collaboration with|together with|alongside|working with|partnering with|collaborating with'
JOINT = re.compile(rf'(?:worked together|collaborated|partnered|teamed up) with (.+?) to '
                   rf'({phrase_pattern(INFINITIVES)})\b(.*)', re.I)
CO_SUBJECT = re.compile(rf'(.+?) and I ({phrase_pattern(ACTIONS)})\b(.*)')
LEADING_FREQ = re.compile(rf'^({FREQ}|(?:every|each) (?:{PERIOD})), +(.+)', re.I)
TRAILING_FREQ = re.compile(rf'(.+?) ({FREQ}|(?:each|every|per) (?:{PERIOD}))$', re.I)
CALENDAR = re.compile(r'(?:Q[1-4]|(?:19|20)\d\d|(?:the )?(?:first|second|third|fourth) quarter|'
                      r'Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|'
                      r'(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|'
                      r'Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?))'
                      r'(?: (?:of )?(?:19|20)\d\d)?', re.I)
QUARTERS = {'first': '1', 'second': '2', 'third': '3', 'fourth': '4'}
COMPOUND_WORK = re.compile(rf'(?:conducted|performed|carried out|undertook|ran) (?:an? |the )?'
                           rf'(?:(?P<freq>{FREQ}) )?(?P<patient>[a-z]+(?: [a-z]+){{0,2}}) '
                           rf'(?P<noun>{phrase_pattern(k[0] for k in NOMINAL_WORK)})'
                           r'(?P<tail>(?: (?:in|using|for|with|during) .+)?)', re.I)


def period_name(phrase):
    return FREQUENCIES.get(phrase.casefold(), phrase.casefold().split()[-1])


def calendar_name(phrase):
    match = re.fullmatch(r'(?:the )?(first|second|third|fourth) quarter(?: (?:of )?((?:19|20)\d\d))?', phrase, re.I)
    if match:
        return ('q' + QUARTERS[match[1].lower()] + ' ' + (match[2] or '')).strip()
    return phrase.casefold()


def temporal_event(fragment):
    """A gerund and an explicit first-person finite action share their subject."""
    first, _, tail = fragment.partition(' ')
    if first.casefold() in GERUNDS:
        return GERUNDS[first.casefold()] + ' ' + tail
    if first == 'I' and tail.partition(' ')[0].casefold() in ACTIONS:
        return tail
    return None


def action_frame(body):
    """Return the predicate in active form together with its scoped adjuncts."""
    extras = []
    effort = False
    if m := LEADING_FREQ.match(body):
        freq, body = m.groups()
        extras.append(('cadence', period_name(freq)))
    if m := PHRASAL.match(body):
        body = PHRASAL_ACTIONS[m[1].casefold()] + body[m.end():]
    if m := LIGHT_VERB.fullmatch(body):
        verb = NOMINAL_WORK.get((m['noun'].casefold(), m['prep'].casefold()))
        if verb:
            body = verb + ' ' + m['object']
            if m['freq']:
                extras.append(('cadence', period_name(m['freq'])))
    elif m := COMPOUND_WORK.fullmatch(body):
        # The named thing being audited or reviewed stays the patient. Don't
        # infer multiple participants from a single 'customer interview'.
        verb = NOMINAL_WORK.get((m['noun'].casefold(), 'of'))
        if (verb and not re.search(r'\b(?:one|two|three|four|five|six|seven|eight|nine|ten|dozen|'
                                   r'hundred|thousand|several|future|pending|proposed|planned|team|'
                                   r'group|joint|pilot)\b', m['patient'], re.I)):
            body = verb + ' ' + m['patient'] + m['tail']
            if m['freq']:
                extras.append(('cadence', period_name(m['freq'])))
    if m := JOINT.fullmatch(body):
        partner, base, rest = m.groups()
        # The infinitive specifies what the collaborators worked toward.
        # It does not by itself assert that the project was completed.
        effort = True
        extras.append(('collaborator', partner))
        body = INFINITIVES[base.casefold()] + rest
    elif m := CO_SUBJECT.fullmatch(body):
        partner, verb, rest = m.groups()
        if partner.startswith('The ') and partner[4:5].islower():
            partner = 'the ' + partner[4:]
        extras.append(('collaborator', partner))
        body = verb + rest
    return body, extras, effort

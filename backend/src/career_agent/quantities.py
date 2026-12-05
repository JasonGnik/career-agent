"""Compare numeric evidence before semantic review of the measured object and claim."""
from calendar import month_abbr, month_name
from dataclasses import dataclass, field, replace
from decimal import Decimal
import re


SMALL = ('zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen '
         'fifteen sixteen seventeen eighteen nineteen').split()
TENS = 'twenty thirty forty fifty sixty seventy eighty ninety'.split()
WORDS = dict(zip(SMALL, range(20))) | dict(zip(TENS, range(20, 100, 10)))
SCALES = {'hundred': 2, 'thousand': 3, 'million': 6, 'billion': 9, 'k': 3, 'm': 6, 'b': 9}
ONES = '(?:' + '|'.join(SMALL[1:10]) + ')'
UNDER_100 = rf"(?:(?:{'|'.join(TENS)})(?:[ -]{ONES})?|{'|'.join(SMALL)})"
GROUP = rf"(?:(?:{ONES}|a) hundred(?: (?:and )?{UNDER_100})?|{UNDER_100})"
# Keep the conjunction in "between five and ten" separate from "one hundred and ten".
SPELLED = re.compile(rf"\b(?:{GROUP}|a)(?: (?:billion|million|thousand)(?: (?:and )?{GROUP})?)*"
                     rf"(?: point (?:{'|'.join(SMALL[:10])})(?: (?:{'|'.join(SMALL[:10])}))*)?\b", re.I)


def _digits(match):
    if match[0].casefold() == 'one' and _singular_reference(match):
        return match[0]
    words = match[0].lower().replace('-', ' ').split()
    if words == ['a']:
        return match[0]
    # Preserve a shared magnitude in "two to three thousand" just as in "2–3K".
    suffix = ''
    if words[-1] in ('thousand', 'million', 'billion') and not any(
            w in ('thousand', 'million', 'billion') for w in words[:-1]):
        suffix = ' ' + words.pop()
    total = group = 0
    for i, word in enumerate(words):
        if word == 'point':
            return str(total + group) + '.' + ''.join(str(WORDS[w]) for w in words[i+1:])
        if word == 'hundred':
            group *= 100
        elif word in SCALES:
            total += group * 10 ** SCALES[word]
            group = 0
        elif word != 'and':
            group += 1 if word == 'a' else WORDS[word]
    return str(total + group) + suffix


AMOUNT = re.compile(
    r'(?:(?P<currency>[$€£]|\b(?:USD|EUR|GBP)\b)\s*(?P<sign>[−-])?)?(?P<digits>\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)'
    r'(?P<scale>\s*(?:[kmb]|hundred|thousand|million|billion)\b)?(?P<plus>\+)?', re.I)
UNITS = {
    '%': '%', 'percent': '%', 'per cent': '%', 'pct': '%', 'percentage point': 'pp',
    'percent point': 'pp', '% point': 'pp', 'basis point': 'bp', 'bp': 'bp',
    '$': 'USD', 'dollar': 'USD', 'usd': 'USD', '€': 'EUR', 'euro': 'EUR', 'eur': 'EUR',
    '£': 'GBP', 'pound': 'GBP', 'gbp': 'GBP', 'times': 'x', 'x': 'x', '×': 'x',
    'hr': 'hour', 'yr': 'year', 'ms': 'millisecond', 'sec': 'second', 'min': 'minute',
}
UNIT = re.compile(r'[ \t-]*(%\s*points?\b|percentage points?\b|percent points?\b|basis points?\b|%|×|'
                  r'(?:per cent|percent|pct|bps?|dollars?|usd|euros?|eur|pounds?|gbp|times|x|'
                  r'ms|millisecond|sec|second|min|minute|hr|hour|day|week|month|quarter|yr|year)s?\b)', re.I)
BOUNDS = {
    'more than': 'gt', 'over': 'gt', 'above': 'gt', 'at least': 'ge', 'no fewer than': 'ge',
    'up to': 'le', 'at most': 'le', 'no more than': 'le', 'not more than': 'le',
    'less than': 'lt', 'fewer than': 'lt', 'under': 'lt',
    'nearly': 'near', 'almost': 'near', 'about': 'approx', 'around': 'approx', 'approximately': 'approx',
}
PREFIX = re.compile(r"\b(" + '|'.join(sorted(BOUNDS, key=len, reverse=True)) + r")\s*$", re.I)
EXACT_ONE = re.compile(r'\b(?:between|exactly|just|only)\s+$', re.I)
REFERENCE = re.compile(r"\s+(?:of|that|which|i|we|you|they|he|she)\b", re.I)
TOPIC = re.compile(r'\s+(?:area|aspect|example|reason|way)\b', re.I)


def _singular_reference(match):
    """Recognize singular references before converting number words into amounts."""
    prefix = match.string[:match.start()]
    tail = match.string[match.end():]
    if (PREFIX.search(prefix) or EXACT_ONE.search(prefix)
            or re.match(r'\s*(?:[+%]|(?:or (?:more|less)|per)\b)', tail, re.I)):
        return False
    if tail.startswith(('-', '‑')) or UNIT.match(tail):
        return False
    return bool(REFERENCE.match(tail) or TOPIC.match(tail) or re.search(r'\beach\s+$', prefix, re.I))


# Keep modifiers and "of" complements together. A number of packages counts
# something different from the same number of items inside those packages.
END_NOUN = set('and or to of in at for on per a an by with using from across as during through than over into '
               'before after alongside while that who which working against each every i we my our were was are is '
               'back about'.split())
NOUN_WORD = re.compile(r'[ \t\-‑]+([^\W\d_]+)\b')
COMPLEMENT = re.compile(r'\s*(?:(?P<of>\bof\s+(?:(?:a|an|the)\s+)?)|/|'
                        r'\b(?:per|an?|(?:(?:for|in|on|to)\s+)?(?:each|every))\s+)')
MEASURES = set(UNITS.values()) | set(
    'hour day week month quarter year minute second millisecond gb mb kb tb gram kilogram liter ‰ ‱'.split())
COLLECTIVES = set('pair dozen set pack box case batch bundle crate carton'.split())
# Numeric calendar notation would otherwise look like a range or a per-X rate.
NUMERIC_DATE = re.compile(
    r'\b(?:(?P<year1>(?:19|20)\d{2})[-/](?P<month1>1[0-2]|0?[1-9])(?:[-/](?P<day1>[0-3]?\d))?'
    r'|(?P<month2>1[0-2]|0?[1-9])/(?:(?P<day2>[0-3]?\d)/)?(?P<year2>(?:19|20)\d{2}))\b')


DATE_PREFIX = re.compile(r'\b(?:class of|graduated in|as of|since|during|fiscal year|'
                         + '|'.join(m.lower() for m in (*month_name, *month_abbr) if m) + r')\.?$')


def _calendar_text(match):
    month = int(match['month1'] or match['month2'])
    day = match['day1'] or match['day2']
    year = match['year1'] or match['year2']
    return f'{month_name[month]} {int(day)}, {year}' if day else f'{month_name[month]} {year}'


def _singular(word):
    if word == 'people':
        return 'person'
    if word in ('series', 'species') or word.endswith(('ss', 'us', 'is')):
        return word
    if word.endswith('ies') and len(word) > 3:
        return word[:-3] + 'y'
    if word.endswith(('ches', 'shes', 'xes', 'sses')):
        return word[:-2]
    return word.removesuffix('s')


def _noun_phrase(tail):
    words = []
    end = 0
    while match := NOUN_WORD.match(tail, end):
        word = match[1]
        if word in END_NOUN:
            break
        words.append(word)
        end = match.end()
    if words:
        words[-1] = _singular(words[-1])
    return ' '.join(words), end


def _unit(tail):
    match = UNIT.match(tail)
    if match:
        raw = match[1].lower()
        singular = raw.removesuffix('s')
        base = UNITS.get(raw, UNITS.get(singular, singular))
        # "3 day passes" counts passes. "3 days" measures time.
        rest, length = _noun_phrase(tail[match.end():])
        return (base + ' ' + rest if rest else base), match.end() + length
    if tail[:1].isalpha():  # e.g. 12GB
        unit, length = _noun_phrase(' ' + tail)
        return unit, max(0, length - 1)
    if tail.startswith(('‰', '‱')):
        return tail[0], 1
    return _noun_phrase(tail)


def _complements(tail):
    """Bind package contents and rate denominators to the quantity that governs them."""
    size = len(tail)
    parts = []
    while marker := COMPLEMENT.match(tail):
        tail = tail[marker.end():].lstrip()
        amount = AMOUNT.match(tail)
        if amount:
            tail = tail[amount.end():].lstrip()
        noun, length = _unit(' ' + tail)
        count = amount[0].replace(',', '') + ' ' if amount else ''
        parts.append((' of ' if marker['of'] else ' per ') + count + noun)
        tail = tail[max(0, length - 1):]
    return ''.join(parts), size - len(tail)


@dataclass(frozen=True)
class Quantity:
    value: Decimal
    unit: str
    bound: str
    # Keep range endpoints together so separate facts cannot manufacture a range.
    end: Decimal | None = None
    precision: Decimal = field(default=Decimal(1), compare=False)
    compound_measure: str = ''  # A number attached to a unit, as in an eight-pack shipment.

    @property
    def head(self):
        primary = self.unit.partition(' per ')[0]
        counted, _, contents = primary.partition(' of ')
        return (counted or contents).split()[-1] if (counted or contents).strip() else ''

    @property
    def measure(self):
        primary, *rates = self.unit.split(' per ')
        counted, *contents = primary.split(' of ')
        words = counted.split()
        measure = self.compound_measure
        if words:
            first = _singular(words[0])
            if words[0] in MEASURES:
                measure = words[0]
            elif first == 'dozen':
                measure = 'dozen' if self.head not in COLLECTIVES or self.head == first else 'dozen ' + self.head
            elif self.head in COLLECTIVES:
                measure = self.head
                # Modified cases can be scenarios or tickets. An explicit "case of"
                # binds a container to its contents.
                if measure == 'case' and len(words) > 1 and not contents:
                    measure = ''
            elif first in COLLECTIVES and words[0] != first:
                measure = first  # "seven pairs counted"
        # Keep explicit divisors, nested package sizes and percent denominators.
        # Ordinary package contents and their modifiers need a semantic judgment.
        qualifiers = []
        for part in contents:
            if measure in ('%', 'pp', 'bp') or AMOUNT.match(part):
                qualifiers.append(('of', _rate_head(part)))
        return measure, tuple(qualifiers), tuple(_rate_head(part) for part in rates)

    def entails_amount(self, claim):
        if (self.value, self.bound, self.end) == (claim.value, claim.bound, claim.end):
            return True
        if (self.bound == 'range' and self.end is not None and not any(self.measure)
                and (not self.head or self.head != claim.head) and 1900 <= self.value <= self.end <= 2100
                and claim.bound == 'exact' and claim.end is None and claim.value in (self.value, self.end)):
            return True
        if claim.end is not None or self.bound not in ('exact', 'ge', 'gt', 'range'):
            return False
        if self.end is not None and self.end < self.value:
            return False
        if claim.bound == 'ge':
            return self.value >= claim.value
        if claim.bound == 'gt':
            return self.value > claim.value or (self.value == claim.value and self.bound == 'gt')
        # Bare currency and percentage figures may be truncated at their last significant
        # place. Plain counts, durations, identifiers and dates require exact evidence.
        if (self.bound == claim.bound == 'exact' and self.measure[0] in ('USD', 'EUR', 'GBP', '%')
                and 0 < claim.value < self.value):
            return self.value - claim.value < claim.precision
        return False


def _rate_head(phrase):
    words = phrase.split()
    if not words:
        return ''
    return ' '.join([words[0], words[-1]]) if len(words) > 1 and AMOUNT.match(words[0]) else words[-1]


def quantities(text):
    text = SPELLED.sub(_digits, NUMERIC_DATE.sub(_calendar_text, text)).casefold()
    matches = list(AMOUNT.finditer(text))
    results = []
    previous_end = 0
    previous_scale = 0
    for i, match in enumerate(matches):
        prefix = text[:match.start()].rstrip()
        gap = text[previous_end:match.start()].strip()
        is_range = bool(results) and (gap in ('-', '–', '—', 'to') or
                                      gap == 'and' and results[-1].bound == 'between')
        digits = match['digits'].replace(',', '')
        if match['sign'] or (prefix.endswith(('−', '-')) and not is_range and not re.search(r'\w-$', prefix)):
            digits = '-' + digits
        scale = SCALES.get((match['scale'] or '').strip(), 0)
        value = Decimal(f'{digits}e{scale}')
        tail = text[match.end():matches[i+1].start() if i+1 < len(matches) else len(text)]
        # A suffix bound may precede the unit ("three or more years") or follow it.
        before_unit = re.match(r'\s+or (more|higher|less|lower)\b', tail)
        offset = before_unit.end() if before_unit else 0
        unit, length = _unit(tail[offset:])
        length += offset
        currency = UNITS.get((match['currency'] or '').strip())
        if currency:
            # "a $1M book" has a currency unit; the following noun describes its object.
            unit = currency if unit not in ('USD', 'EUR', 'GBP', '%', 'pp') or unit == currency else currency + unit
        complement, consumed = _complements(text[match.end() + length:])
        unit += complement
        length += consumed
        exponent = value.as_tuple().exponent if '.' in digits else value.normalize().as_tuple().exponent
        precision = Decimal(10) ** exponent
        bound = PREFIX.search(prefix)
        kind = BOUNDS[bound[1]] if bound else 'exact'
        suffix = tail[length:].lstrip()
        suffix_bound = before_unit or re.match(r'or (more|higher|less|lower)\b', suffix)
        if match['plus'] or suffix.startswith('+') or (suffix_bound and suffix_bound[1] in ('more', 'higher')):
            kind = 'ge' if kind == 'exact' else kind
        elif suffix_bound:
            kind = 'le' if kind == 'exact' else kind
        if prefix.endswith('between'):
            kind = 'between'
        if is_range and results[-1].end is None:
            first = results[-1]
            first_value = first.value
            if not previous_scale and scale and first_value <= Decimal(digits):
                first_value = first_value.scaleb(scale)  # $1–2M
            if first.unit in ('USD', 'GBP', 'EUR') and not currency and not UNIT.match(tail):
                # "$1–2M budget" shares currency and scale. An explicit rate
                # on the upper endpoint applies to the entire range.
                unit = first.unit + complement
                first = replace(first, unit=unit)
            if not unit or not first.unit or first.unit == unit:
                results[-1] = Quantity(first_value, unit or first.unit, 'range', value)
            else:
                results.append(Quantity(value, unit, kind, precision=precision))
        else:
            results.append(Quantity(value, unit, kind, precision=precision))
        if unit and tail.lstrip().startswith(('-', '‑')):
            modifier = _singular(unit.split()[0])
            if modifier in COLLECTIVES:
                results[-1] = replace(results[-1], compound_measure=modifier)
        q = results[-1]
        if (1900 <= value <= 2100 and re.fullmatch(r'\d{4}', match['digits'])
                and DATE_PREFIX.search(prefix) and not any(q.measure)):
            results[-1] = replace(q, unit='')  # A word following a dated year is not its counted object.
        previous_end = match.end() + min(length, len(tail))
        previous_scale = scale
    return results


def _match(claim, observed, *, preserve=False):
    """Return exact, ambiguous, or missing against one observation."""
    same_head = [q for q in observed if q.head == claim.head and q.measure == claim.measure]
    possible = False
    for q in observed:
        observed_unit, *observed_rates = q.measure
        claimed_unit, *claimed_rates = claim.measure
        if observed_rates != claimed_rates:
            continue
        if observed_unit != claimed_unit and q.unit != claim.unit:
            # A qualified count can retain the collective as its head while its
            # packaging sense is ambiguous ("cases" and "labeled cases").
            if not (q.head == claim.head and {observed_unit, claimed_unit} == {'', q.head}):
                continue
        if not q.entails_amount(claim):
            continue
        if claim.value not in (q.value, q.end) and not claimed_unit and q.head != claim.head:
            continue  # A lower threshold needs the same measured object.
        if preserve and (q.value, q.bound, q.end) != (claim.value, claim.bound, claim.end):
            continue
        if q.head == claim.head:
            return 'exact' if q.unit and q.unit == claim.unit else 'ambiguous'
        if not q.head or not claim.head:
            return 'ambiguous'  # No explicit pair of counted objects to swap.
        possible = True
    # Only a competing explicit count of the claimed head establishes a swap.
    # Calendar years can introduce a degree or title and have no counted head.
    if possible and not same_head:
        return 'ambiguous'
    return 'missing'


def quantity_evidence(proposed, facts):
    """Return hard vetoes and the ambiguous quantities to point out to the reviewer."""
    if not proposed:
        return [], []
    observations = [quantities(str(f['quote'] or f['value'])) for f in facts]
    missing, hints = [], []
    for claim in proposed:
        matches = [_match(claim, observed) for observed in observations]
        if 'exact' in matches:
            continue
        if 'ambiguous' in matches:
            hints.append(f'{claim.value:f} {claim.unit}'.strip())
        else:
            missing.append(claim)
    return missing, hints


def unsupported_quantities(proposed, facts):
    return quantity_evidence(proposed, facts)[0]


def dropped_quantities(original, rewrite):
    rewritten = quantities(rewrite)
    return any(_match(q, rewritten, preserve=True) == 'missing' for q in quantities(original))

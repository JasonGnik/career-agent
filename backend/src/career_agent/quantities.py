"""Compare numeric evidence before semantic review of the measured object and claim."""
from dataclasses import dataclass, field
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
# For counts, retain the counted noun in phrases such as "12 sample stores".
END_NOUN = set('and or to of in at for on per a an by with using from across as during through than over into '
               'before after alongside while that who which working against each'.split())


def _unit(tail):
    match = UNIT.match(tail)
    if match:
        raw = match[1].lower()
        singular = raw.removesuffix('s')
        return UNITS.get(raw, UNITS.get(singular, singular)), match.end()
    # Keep attached units (e.g. 12GB) separate from unitless counts.
    attached = re.match(r'[a-z]+|[‰‱]', tail, re.I)
    if attached:
        return attached[0], attached.end()
    end = 0
    head = plural = ''
    for token in re.finditer(r'\s+([a-z]+)\b', tail, re.I):
        word = token[1].lower()
        if token.start() != end or word in END_NOUN:
            break
        end = token.end()
        head = word
        if word.endswith('s') or word == 'people':
            plural = word
    return (plural or head).removesuffix('s'), end


@dataclass(frozen=True)
class Quantity:
    value: Decimal
    unit: str
    bound: str
    # Keep range endpoints together so separate facts cannot manufacture a range.
    end: Decimal | None = None
    precision: Decimal = field(default=Decimal(1), compare=False)

    def supports(self, claim):
        if self.unit != claim.unit:
            return False
        if self == claim:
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
        if (self.bound == claim.bound == 'exact' and self.unit in ('USD', 'EUR', 'GBP', '%')
                and 0 < claim.value < self.value):
            return self.value - claim.value < claim.precision
        return False


def quantities(text):
    text = SPELLED.sub(_digits, text).casefold()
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
        # Denominators and measured activities still go to the semantic checker.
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
                unit = first.unit  # "$1–2M budget" shares both the currency and the scale.
            if not unit or not first.unit or first.unit == unit:
                results[-1] = Quantity(first_value, unit or first.unit, 'range', value)
            else:
                results.append(Quantity(value, unit, kind, precision=precision))
        else:
            results.append(Quantity(value, unit, kind, precision=precision))
        previous_end = match.end() + length
        previous_scale = scale
    return results


def unsupported_quantities(proposed, facts):
    if not proposed:
        return []
    observed = {q for f in facts for key in ('quote', 'value') for q in quantities(str(f[key]))}
    return [q for q in proposed if not any(source.supports(q) for source in observed)]

"""Compare numeric evidence before semantic review of the measured object and claim."""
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
    words = match[0].lower().replace('-', ' ').split()
    if words == ['a'] or (words == ['one'] and re.match(r"\s+I(?:\s|['’])", match.string[match.end():])):
        # In "this is one I would welcome", one is a pronoun.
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
# Keep modifiers and "of" complements together. A number of packages counts
# something different from the same number of items inside those packages.
END_NOUN = set('and or to of in at for on per a an by with using from across as during through than over into '
               'before after alongside while that who which working against each every i we my our were was are is '
               'back about'.split())
NOUN_WORD = re.compile(r'[ \t\-‑]+([^\W\d_]+)\b')
COMPLEMENT = re.compile(r'\s*(?:(?P<of>\bof\s+(?:(?:a|an|the)\s+)?)|/|'
                        r'\b(?:per|an?|(?:(?:for|in|on|to)\s+)?(?:each|every))\s+)')
YEAR_PREFIX = set('in since until through during year january february march april may june july august '
                  'september october november december jan feb mar apr jun jul aug sep sept oct nov dec'.split())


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
    wording: str = ''

    def supports(self, claim):
        if self.unit != claim.unit or self.wording != claim.wording:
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
        graduate = re.match(r'\s+graduate\b', tail) and unit == 'graduate'
        if 1900 <= value <= 2100 and graduate:
            unit = ''  # Calendar year in "expected 2026 graduate". Plural "graduates" is a count.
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
        q = results[-1]
        if not q.unit:
            # Without a following unit, the words before a number can carry
            # the whole measure ("limited the load to 8"). Preserve that wording
            # unless this is a calendar year or a pair of calendar endpoints.
            preceding_word = prefix.rpartition(' ')[2].rstrip('.')
            year_context = (graduate or preceding_word in YEAR_PREFIX or text.strip(' .') == digits
                            or q.end is not None and 1900 <= q.value <= 2100)
            year = year_context and 1900 <= value <= 2100 and re.fullmatch(r'\d{4}', match['digits'])
            if not year:
                results[-1] = replace(q, wording=' '.join(text.split()).rstrip('.!?'))
        previous_end = match.end() + min(length, len(tail))
        previous_scale = scale
    return results


def _supports_quantity(claim, observed):
    if any(source.supports(claim) for source in observed):
        return True
    # A graduation year may be printed alone or as the endpoint of a dated
    # program. Do not apply this exception to counts in the same numeric range.
    return (claim.bound == 'exact' and claim.end is None and not claim.unit and not claim.wording
            and 1900 <= claim.value <= 2100 and any(
                not s.unit and s.bound == 'range' and 1900 <= s.value <= s.end <= 2100
                and claim.value in (s.value, s.end) for s in observed))


def unsupported_quantities(proposed, facts):
    missing = list(proposed)
    for fact in facts:
        if not missing:
            break
        # An extracted value can abbreviate a counted phrase. Prefer its
        # source wording whenever the observation includes a quote.
        observed = quantities(str(fact['quote'] or fact['value']))
        missing = [q for q in missing if not _supports_quantity(q, observed)]
    return missing

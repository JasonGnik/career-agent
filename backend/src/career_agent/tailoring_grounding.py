"""Check an entire qualification against the observation for the same resume entry."""

import re

from .profile_projection import usable
from .tailoring_keywords import TOOLS, mentions
from .writing import numeric_values

# Only the first verb may change. The suffix keeps the subject matter, attribution,
# polarity, units and scope. A bag of individually supported words cannot prove those.
VERB_PAIRS = {'Reduced': 'Decreased', 'Decreased': 'Reduced',
              'Utilized': 'Used', 'Used': 'Utilized'}
PUBLIC_PREFIXES = ('identity.', 'profile.headline', 'profile.summary', 'experience.',
                   'skills.', 'education.', 'certifications.', 'languages.')


def fact_kind(key):
    if key.endswith('.company'):
        return 'employer'
    if key.endswith('.title') or key == 'profile.headline':
        return 'title'
    if key.endswith(('.dates', '.start', '.end')):
        return 'date'
    if key.startswith('skills.'):
        return 'skill'
    if key.startswith('certifications.'):
        return 'certification'
    if '.bullet.' in key or key == 'profile.summary':
        return 'qualification'
    return key.rsplit('.', 1)[-1] if not key.startswith('languages.') else 'language'


def wording_options(fact):
    """Enumerate the closed set of spellings the proposal checker can establish."""
    value = fact['value']
    yield value
    if fact_kind(fact['key']) != 'qualification':
        return
    # A letter can provide the final period as part of its enclosing sentence.
    stem = value.removesuffix('.')
    yield stem
    yield stem + '.'
    first, space, tail = stem.partition(' ')
    if '.bullet.' in fact['key'] and first in VERB_PAIRS and space:
        yield VERB_PAIRS[first] + ' ' + tail
        yield VERB_PAIRS[first] + ' ' + tail + '.'


def ground_qualification(text, fact_rows):
    """Accept a whole observation or its constrained rewrite. Return inspectable atomic claims."""
    sources = [f for f in fact_rows if f['key'].startswith(PUBLIC_PREFIXES) and usable(f)
               and isinstance(f['value'], str)]
    rows = [f for f in sources if text in wording_options(f)]
    if not rows:
        reason = 'The wording changes the cited fact or its attribution.'
        if not sources:
            reason = 'There is no active, sufficiently confident fact for this claim.'
        elif numeric_values(text) - numeric_values('\n'.join(f['value'] for f in sources)):
            reason = 'A proposed number or metric is absent from this line’s evidence.'
        return {'grounded': False, 'fact_ids': [], 'claims': [],
                'flags': [reason]}
    ids = list(dict.fromkeys(f['id'] for f in rows))
    kind = fact_kind(rows[0]['key'])
    claims = [{'kind': kind, 'text': text, 'fact_ids': ids, 'grounded': True}]
    if kind == 'qualification':
        # The complete relationship is checked above before offering smaller highlights.
        # A true metric from a different role cannot qualify a proposed statement.
        for number in sorted(numeric_values(text)):
            claims.append({'kind': 'metric', 'text': number, 'fact_ids': ids, 'grounded': True})
        for tool in TOOLS:
            if mentions(text, tool):
                claims.append({'kind': 'tool', 'text': tool, 'fact_ids': ids, 'grounded': True})
        # Named expressions outside the small tool vocabulary remain inspectable as well.
        for name in re.findall(r'(?<![\w.])(?:[A-Z][a-zA-Z0-9+#.-]*(?: [A-Z][a-zA-Z0-9+#.-]*)*)', text):
            name = name.rstrip('.')
            if name and not text.startswith(name) and name.casefold() not in {t.casefold() for t in TOOLS}:
                claims.append({'kind': 'named_mention', 'text': name, 'fact_ids': ids, 'grounded': True})
    return {'grounded': True, 'fact_ids': ids, 'claims': claims, 'flags': []}

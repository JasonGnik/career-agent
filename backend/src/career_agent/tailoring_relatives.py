"""Prove a change in the voice of a relative clause without changing its actor."""
import re
from dataclasses import dataclass

from .tailoring_vocabulary import ACTIONS, PARTICIPLE_FORMS, phrase_pattern


# The relative subject is an explicit noun phrase in both readings. Its predicate
# stays subordinate; it never becomes the candidate's action.
FINITE = phrase_pattern(ACTIONS) + r'|[A-Za-z]+ed'
PARTICIPLE = phrase_pattern(PARTICIPLE_FORMS.keys()) + '|' + FINITE
WORD = r"[\w’'-]+"
ACTOR = rf"{WORD}(?: {WORD}){{0,5}}?"
TAIL = r'(?P<tail> (?:to|for|in|on|at|with|during|before|after|from|using) .+)?'
ACTIVE = re.compile(rf'(?P<head>.+?) (?:that|which) (?P<actor>{ACTOR}) (?P<verb>{FINITE}){TAIL}$', re.I)
PASSIVE = re.compile(rf'(?P<head>.+?) (?:(?:that|which) (?:was|were) )?'
                     rf'(?P<verb>{PARTICIPLE}) by (?P<actor>{ACTOR}){TAIL}$', re.I)
RESTRICTION = re.compile(r"\b(?:and|or|but|no|not|never|only|without|unless|if|failed|was|were|is|are)\b", re.I)
RELATIVE = re.compile(r' (?:that|which|where|whose|who|whom) ', re.I)
# Dropping a restrictive relative is sound for an existential work claim
# ("archived a letter which ..."). It changes a universal or a rate.
QUANTIFIED = re.compile(r'\b(?:all|any|each|every|both|few|many|most|more|less|only|'
                        r'either|neither|exclusively|no|none|everybody|everyone)\b', re.I)


@dataclass(frozen=True)
class Relative:
    head: str
    text: str
    actor: str
    action: str
    tail: str
    passive: bool


def _read(text):
    line = text.strip().removesuffix('.')
    # Keep punctuation, polarity, and multiple subordinate clauses literal.
    if re.search(r'[;!?\n]|\.\s', line):
        return None
    active = ACTIVE.fullmatch(line)
    m = active or PASSIVE.fullmatch(line)
    if not m or RESTRICTION.search(m['actor']):
        return None
    head, actor, verb = m['head'], m['actor'], m['verb'].casefold()
    if active and (verb not in ACTIONS and not verb.endswith('ed')):
        return None
    action = verb if active else PARTICIPLE_FORMS.get(verb, verb)
    tail = m['tail'] or ''
    return Relative(head, line[len(head):].strip(), actor.removeprefix('the '), action, tail, not active)


def relative_proof(source, proposal):
    """Return the two main clauses only after proving the complete relative claim."""
    observed, proposed = _read(source), _read(proposal)
    if not observed or not proposed:
        return None
    if (observed.actor, observed.action, observed.tail) != (proposed.actor, proposed.action, proposed.tail):
        return None
    # Anchor the attached noun. Independent checks below still have to prove the
    # entire main clause. A changed relative head can change who did what.
    if observed.head.split()[-1] != proposed.head.split()[-1]:
        return None
    return observed.head, proposed.head, proposed.text


def existential_antecedent(source):
    """Find completed work described before an optional relative clause."""
    body = source.strip().removesuffix('.')
    if re.search(r'[;!?\n]|\.\s', body):
        return None
    if boundary := RELATIVE.search(body):
        return body[:boundary.start()].rstrip(',')
    if (relative := _read(source)) and relative.passive:
        return relative.head
    return None

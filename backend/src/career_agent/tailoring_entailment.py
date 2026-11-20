"""Compare one proposed clause with one source clause. Never pool support across predicates."""
from collections import Counter, defaultdict
from dataclasses import replace
from decimal import Decimal

from .tailoring_actions import FREQUENCIES
from .tailoring_claims import Clause, DAY_UNITS, QUALIFIER, SCOPE
from .tailoring_nominals import MONETARY_HEADS, MONEY
from .tailoring_phrases import alternative_argument_layouts
from .tailoring_vocabulary import HYPERNYMS, INFINITIVES


def _reason(text, message):
    return f"'{text}' {message}."


def _measure_supported(proposed, observed, can_weaken):
    if proposed.kind != observed.kind:
        return False
    p, o = proposed.measure, observed.measure
    if not p or not o:
        return False
    if p == o:
        return True
    if (p.unit != o.unit or proposed.kind == 'date' or p.unit in DAY_UNITS or not can_weaken
            or o.bound not in ('', 'at least', 'over')):
        return False
    if p.bound == 'over':
        return p.value < o.value or (p.value == o.value and o.bound == 'over')
    if p.bound == 'at least':
        return p.value <= o.value
    if p.bound or o.bound or not (0 < p.value < o.value):
        return False
    # An unqualified smaller number must be a truncation at its last significant place.
    # E.g. 43% -> 40% and 1.2M -> 1M, while 43% -> 39% invents precision.
    place = Decimal(10) ** p.value.normalize().as_tuple().exponent
    return o.value < p.value + place


def _supported(p, o, can_weaken):
    if p.measure or o.measure:
        return _measure_supported(p, o, can_weaken)
    if p.kind in {'named_mention', 'title', 'credential'} or o.kind in {'named_mention', 'title', 'credential'}:
        return p.text == o.text
    if p.kind != o.kind:
        return False
    return p.key == o.key or (o.key, p.key) in HYPERNYMS


def _predicate_error(proposed, observed):
    if proposed.key == observed.key:
        return None
    if proposed.key == 'oversaw' and observed.key in {'managed', 'led', 'directed', 'supervised', 'headed'}:
        return None
    if proposed.key in SCOPE and observed.key in SCOPE:
        if SCOPE[proposed.key] <= min(2, SCOPE[observed.key]):
            return None
        if SCOPE[proposed.key] == SCOPE[observed.key]:
            # Delivering an artifact and constructing it can involve different people.
            if 'delivered' in (proposed.key, observed.key):
                return _reason(proposed.text, f"claims a different duty from '{observed.text}'")
            return None
        if SCOPE[proposed.key] < SCOPE[observed.key]:
            return _reason(proposed.text, f"claims a different responsibility from '{observed.text}'")
        return _reason(proposed.text, f"overstates '{observed.text}' in the cited fact")
    return _reason(proposed.text, f"changes the cited action '{observed.text}'")


# These predicates count completed items or people served. Counting a threshold,
# a deadline or an amount owed has different entailments.
COUNTED_WORK = {
    'analyzed', 'audited', 'built', 'closed', 'completed', 'conducted', 'coordinated', 'delivered',
    'designed', 'documented', 'evaluated', 'facilitated', 'handled', 'hosted', 'interviewed',
    'launched', 'led', 'managed', 'organized', 'prepared', 'processed', 'produced', 'published',
    'reached', 'recruited', 'resolved', 'reviewed', 'shipped', 'sold', 'supported', 'tested', 'trained', 'wrote',
}
DETAIL_MODIFIERS = {
    'automated', 'custom', 'customized', 'detailed', 'digital', 'electronic', 'interactive',
    'online', 'printed', 'remote', 'reusable', 'technical', 'virtual', 'visual', 'written',
}
DOCUMENT_HEADS = {
    'agenda', 'analysis', 'article', 'brief', 'campaign', 'checklist', 'dashboard', 'dataset', 'deck',
    'diagram', 'document', 'email', 'form', 'guide', 'invoice', 'letter', 'manual', 'memo', 'message',
    'newsletter', 'plan', 'presentation', 'proposal', 'report', 'schedule', 'specification', 'survey',
}


def _counted_items(clause, arg):
    items = arg.claims
    return (clause.predicate.key in COUNTED_WORK and arg.relation == 'object'
            and len(items) >= 2 and items[0].measure and items[0].measure.unit == ''
            and all(c.kind == 'content' and c.key.isalpha() for c in items[1:])
            and items[-1].key.endswith('s'))


def _lower_count_bound(wanted, actual, relation):
    # An explicit bound on a count is true even for an unfamiliar activity.
    # "Filed 27 applications" entails "filed over 20 applications". Keep the
    # counted noun, all modifiers and all other numbers aligned below.
    if not wanted or not actual or not (p := wanted[0].measure) or not (o := actual[0].measure):
        return False
    if p.bound not in {'over', 'at least'} or relation not in {'object', 'for', 'across', 'among', 'with'}:
        return False
    if o.unit in {'people', 'user', 'employee'} and len(actual) == 1:
        return True
    # An explicit denominator doesn't change which items were counted. It is
    # still a required, independently compared atom (27 invoices *per day*).
    nouns = actual[1:-1] if actual[-1].kind == 'rate' else actual[1:]
    return (o.unit == '' and nouns and nouns[-1].key.endswith('s')
            and all(c.kind == 'content' and c.key.isalpha() for c in nouns))


def _conjuncts(items):
    """Split a list only when each member has its own noun head."""
    if QUALIFIER.search(' '.join(c.text for c in items)):
        return ()
    parts = [[]]
    determined = set()
    for c in items:
        if c.key in {'and', ','}:
            if parts[-1]:
                parts.append([])
        elif c.key in {'a', 'an', 'the'} and not parts[-1]:
            determined.add(len(parts) - 1)
        else:
            parts[-1].append(c)
    if len(parts) < 2 or not all(parts) or not any(c.key == 'and' for c in items):
        return ()
    for index, part in enumerate(parts):
        head = part[-1]
        if (any(c.key in {'or', 'nor', 'not', 'neither', 'both', 'between'} for c in part)
                or head.kind != 'tool' and head.key.removesuffix('s') not in DOCUMENT_HEADS
                and not (index in determined or index == 0 and 1 in determined)
                and not (part[0].measure and head.kind == 'content' and head.key.endswith('s'))):
            return ()
    return parts


def _argument_error(proposed, observed, clause):
    wanted, actual = proposed.claims, observed.claims
    # "Reviewed monthly invoices" entails reviewing invoices. On a measured outcome
    # the cadence can instead be the denominator, as in "cut monthly costs by 20%".
    if (observed.relation in {'object', 'for'} and not clause.result
            and clause.predicate.kind not in {'direction', 'literal_action'}
            and not any(c.measure for a in clause.arguments if a.relation not in {'across', 'among'}
                        for c in a.claims)):
        retained = {c.key for c in wanted}
        actual = tuple(c for c in actual if c.kind != 'content' or c.key not in FREQUENCIES or c.key in retained)
    if _counted_items(clause, observed) and wanted and not wanted[0].measure:
        count = actual[0].measure
        if count.value > 1 and count.bound in {'', 'at least', 'over'}:
            actual = actual[1:]
    if observed.relation == 'object' and clause.predicate.key in COUNTED_WORK and not clause.result:
        # An explicitly described artifact is also an instance of the same artifact
        # without its delivery-format adjective. Keep the head, quantities and bounds.
        if wanted and actual and actual[-1].key.removesuffix('s') in DOCUMENT_HEADS:
            retained = {c.key for c in wanted}
            actual = tuple(c for c in actual if c.kind != 'content' or c.key not in DETAIL_MODIFIERS or c.key in retained)
    # A final PP may qualify only the last member. A self-contained object or
    # a final topic list with independent heads has no such qualifier to reassign.
    if ((observed.relation == 'object' and len(clause.arguments) == 1 and clause.predicate.key in
         COUNTED_WORK | {'filed', 'printed', 'collected'}) or
            (observed.relation == 'about' and observed == clause.arguments[-1])):
        if not clause.result:
            for part in _conjuncts(actual):
                if len(part) == len(wanted) and all(_supported(p, o, False) for p, o in zip(wanted, part)):
                    return None
    can_weaken = _can_weaken(observed, clause) or _lower_count_bound(wanted, actual, observed.relation)
    for p, o in zip(wanted, actual):
        if not _supported(p, o, can_weaken):
            return _reason(p.text, f"does not match '{o.text}' in the cited {observed.relation} phrase")
    if len(wanted) > len(actual):
        return _reason(wanted[len(actual)].text, f"has no evidence in the cited {observed.relation} phrase")
    if len(wanted) < len(actual):
        phrase = ' '.join(p.text for p in wanted)
        return _reason(phrase, f"omits '{actual[len(wanted)].text}' from the cited {observed.relation} phrase")
    return None


def _optional(arg, source):
    # Keep measured populations, time windows, baselines and object qualifiers. "Reduced
    # latency in a simulation" cannot become an unqualified latency improvement.
    if source.predicate.kind == 'literal_action':
        return False
    if arg.relation == 'team role':
        return any(a.relation == 'team size' for a in source.arguments)
    if arg.relation in {'calendar', 'cadence'}:
        return (source.predicate.key in COUNTED_WORK and not source.result
                and not any(c.measure for a in source.arguments if a != arg for c in a.claims))
    if arg.relation not in {'instrument', 'for', 'at', 'by'}:
        return False
    phrase = ' '.join(c.text for c in arg.claims)
    if QUALIFIER.search(phrase):
        return False
    if arg.relation == 'by':
        if source.predicate.kind != 'direction' or len(arg.claims) != 1:
            return False
        amount = arg.claims[0].measure
        return bool(amount and amount.value > 0 and amount.bound in {'', 'at least', 'over'})
    if arg.relation == 'at':
        return source.predicate.kind != 'direction' and all(c.kind == 'named_mention' for c in arg.claims)
    if arg.relation == 'for':
        # A recipient can be omitted from "delivered 20 workshops for retailers".
        # A population or time period on a measured outcome can be its denominator.
        if source.predicate.kind == 'direction' or any(c.measure for c in arg.claims):
            return False
        if source.predicate.key not in COUNTED_WORK and any(c.measure for a in source.arguments for c in a.claims):
            return False
    return True


def _can_weaken(argument, clause):
    predicate = clause.predicate
    # Only a standalone measure in a recognized outcome slot can be rounded. A signed
    # number, ratio, '<40%' ceiling or '40 or fewer' contains additional tokens.
    items = argument.claims
    if not items or not items[0].measure:
        return False
    if len(items) == 1:
        if argument.relation == 'of' and predicate.key in {'managed', 'owned'}:
            return (items[0].measure.unit in {'$', '£', '€'} and any(
                a.relation == 'object' and [c.key for c in a.claims] == ['budget'] for a in clause.arguments
            ))
        if argument.relation == 'object' and items[0].measure.unit in {'user', 'employee', 'people'}:
            return predicate.key in {'managed', 'assisted', 'supported', 'reached', 'trained'}
        return (argument.relation == 'by' and predicate.kind == 'direction'
                or argument.relation == 'object' and predicate.key in {'saved', 'reached'}
                or argument.relation == 'for' and items[0].measure.unit == 'user')
    if (argument.relation == 'object' and len(items) >= 2 and items[-1].key in MONETARY_HEADS
            and items[0].measure.unit in MONEY and all(i.kind == 'content' for i in items[1:])):
        return (predicate.key in {'saved', 'generated', 'earned', 'raised', 'sold', 'won'}
                or items[-1].key == 'budget' and predicate.key in {'managed', 'owned', 'oversaw'})
    return _counted_items(clause, argument)


def _phrase(arg):
    return ' '.join(c.text for c in arg.claims)


def _match_relation(wanted, actual, clause):
    """Find a distinct witness for each phrase, consuming required source phrases first."""
    # A generalization can match two source phrases. Move an earlier assignment if
    # a later one has only one witness (the standard augmenting-path matching rule).
    witnesses = [[j for j, p in enumerate(wanted) if not _argument_error(p, o, clause)] for o in actual]
    assigned = {}

    def assign(i, seen):
        for j in witnesses[i]:
            if j not in seen:
                seen.add(j)
                if j not in assigned or assign(assigned[j], seen):
                    assigned[j] = i
                    return True
        return False

    required = [not _optional(a, clause) for a in actual]
    missing = []
    for i in sorted(range(len(actual)), key=lambda n: required[n], reverse=True):
        if not assign(i, set()) and required[i]:
            missing.append(_reason(_phrase(actual[i]), f"is required to preserve the cited {actual[i].relation} phrase"))
    for j, arg in enumerate(wanted):
        if j not in assigned:
            if actual and (error := _argument_error(arg, actual[0], clause)):
                return [error]
            return [_reason(_phrase(arg), f"has no unused matching {arg.relation} phrase in the cited fact")]
    return missing


def _attachment_sensitive(args):
    # Repeated, unlabelled deltas or coordinated clauses can bind the same unit
    # to two different objects. An unresolved attachment keeps its local order.
    measured = Counter(a.relation for a in args if any(c.measure for c in a.claims))
    relations = Counter(a.relation for a in args)
    repeated = {r for r, n in relations.items() if n > 1 and r not in {'instrument', 'object'}}
    if len(repeated) > 1:
        # "for suppliers in Peru, for buyers in Chile": pairing either set of
        # phrases independently can move the country to a different participant.
        return True
    for role, count in measured.items():
        if count > 1 and (role in {'by', 'from', 'to'} or set(relations) - {role, 'object', 'instrument'}):
            return True
    for arg in args:
        words = [c.key for c in arg.claims]
        if not words:
            continue
        if {'but', 'which', 'who', 'where', 'that', 'while', 'before', 'after', ';'}.intersection(words):
            return True
        separators = {'and', 'or', ','}
        if separators.intersection(words) and (
                words[0] in separators or words[-1] in separators or relations[arg.relation] > 1):
            return True
    return False


def _ordered_projection(wanted, actual, clause):
    # Positions are offsets in the proposal reachable after reading a source
    # phrase. Optional source detail can disappear without moving an attachment.
    offsets = {0}
    for source in actual:
        matched = {i + 1 for i in offsets if i < len(wanted) and wanted[i].relation == source.relation
                   and not _argument_error(wanted[i], source, clause)}
        offsets = matched | offsets if _optional(source, clause) else matched
    return len(wanted) in offsets


def _dependent_edges(args):
    for parent, child in zip(args, args[1:]):
        if child.relation in {'of', 'without'} or (
                child.relation == 'to' and child.claims and child.claims[0].key in INFINITIVES):
            yield parent, child


def _preserves_attachments(wanted, actual, clause):
    if _attachment_sensitive(actual) or _attachment_sensitive(wanted):
        if not _ordered_projection(wanted, actual, clause):
            return False
    # An unresolved "of" complement belongs to the same head phrase. Other
    # independent adjuncts can move around that pair.
    return all(any(p.relation == parent.relation and c.relation == child.relation
                   and not _argument_error(p, parent, clause) and not _argument_error(c, child, clause)
                   for parent, child in _dependent_edges(actual))
               for p, c in _dependent_edges(wanted))


def _by_relation(args):
    groups = defaultdict(list)
    for arg in args:
        groups[arg.relation].append(arg)
    return groups


def _argument_errors(proposed, observed):
    wanted, actual = _by_relation(proposed.arguments), _by_relation(observed.arguments)
    errors = []
    for role in dict.fromkeys([*wanted, *actual]):
        errors.extend(_match_relation(wanted[role], actual[role], observed))
    if not errors and not _preserves_attachments(proposed.arguments, observed.arguments, observed):
        errors.append(_reason(proposed.text, 'changes which phrase a qualifier or quantity describes'))
    return errors


def clause_errors(proposed: Clause, observed: Clause):
    if proposed.text.removesuffix('.') == observed.text.removesuffix('.'):
        return []
    if proposed.predicate is None or observed.predicate is None:
        source_words = {c.key for a in observed.arguments for c in a.claims}
        for arg in proposed.arguments:
            for c in arg.claims:
                if c.key not in source_words and c.kind in (
                    'scope', 'title', 'credential', 'metric', 'date', 'duration', 'tool', 'polarity'
                ):
                    return [_reason(c.text, f"is an unsupported {c.kind} in this line's evidence")]
        return [_reason(proposed.text, f"has no matching action and attribution in '{observed.text}'")]
    if observed.passive and not proposed.passive:
        return [_reason(proposed.text, 'attributes an action to the candidate without an explicit actor')]
    if observed.effort and not proposed.effort:
        return [_reason(proposed.text, 'claims completion of a cited joint effort')]
    errors = []
    if reason := _predicate_error(proposed.predicate, observed.predicate):
        errors.append(reason)
    if proposed.predicate.key == 'managed' and observed.predicate.key != 'managed':
        if any(c.key in {'team', 'teams', 'people', 'staff', 'department', 'employees', 'engineers'}
               or c.measure and c.measure.unit in {'employee', 'people'}
               for a in proposed.arguments for c in a.claims):
            errors.append(_reason(proposed.text, 'adds personnel management to the cited action'))
    if not proposed.arguments:
        errors.append(_reason(proposed.text, 'has no supported object or result'))
    if errors:
        return errors
    errors = _argument_errors(proposed, observed)
    if errors:
        for args in alternative_argument_layouts(proposed, observed):
            if not _argument_errors(proposed, replace(observed, arguments=args)):
                return []
    return errors

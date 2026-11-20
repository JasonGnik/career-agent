"""Surface variants of quantities, ownership, and audience in otherwise fixed noun phrases."""

from dataclasses import replace
import re

from . import tailoring_vocabulary as vocabulary


MONEY = {'$', '£', '€', 'usd'}
MONETARY_HEADS = {
    'budget', 'budgets', 'capital', 'contracts', 'costs', 'deals', 'donations', 'expenses',
    'fees', 'funding', 'investment', 'profit', 'revenue', 'sales', 'savings', 'spend', 'spending',
}
# These heads identify an explicit topic or activity in both "review of X" and "X review".
GENITIVE_HEADS = {
    'analysis', 'assessment', 'assessments', 'audit', 'audits', 'deployment', 'deployments',
    'evaluation', 'evaluations', 'examination', 'inspection', 'inspections', 'maintenance',
    'migration', 'migrations', 'monitoring', 'review', 'reviews', 'testing', 'verification',
}
# These artifacts have an intended reader or participant. E.g. "customer handbook" can
# name the audience; "customer findings" can instead identify who made the findings.
AUDIENCE_HEADS = {'guide', 'guides', 'handbook', 'handbooks', 'manual', 'manuals', 'onboarding',
                  'orientation', 'newsletter', 'newsletters', 'training', 'tutorial', 'tutorials'}
AUDIENCES = {'analyst', 'associate', 'buyer', 'client', 'customer', 'designer', 'developer',
             'distributor', 'employee', 'engineer', 'executive', 'hire', 'manager', 'merchant',
             'operator', 'partner', 'recruit', 'representative', 'seller', 'staff', 'student',
             'supplier', 'technician', 'trainee', 'user', 'vendor', 'volunteer', 'worker'}
READER_MODIFIERS = {'new', 'existing', 'returning', 'prospective', 'remote', 'technical', 'field'}
PORTFOLIO = {'accounts', 'clients', 'contracts', 'deals', 'products', 'programs', 'projects', 'properties'}


def attributive_word(claim):
    """Only an attributive noun can shed plural marking: 'claims department'/'claim costs'.

    A free-standing object retains its original number. E.g. building one application
    cannot become building applications through this rule.
    """
    word = claim.key
    if claim.kind != 'content' or not re.fullmatch(r'[a-z]+', word):
        return claim
    # "securities trading" and "security trading" name different lines of work.
    if word in {'securities', 'sales', 'operations', 'earnings', 'savings', 'goods',
                'customs', 'means', 'axes', 'news', 'communications', 'facilities'}:
        return claim
    if word.endswith('ies') and len(word) > 4:
        key = word[:-3] + 'y'
    elif word.endswith(('ches', 'shes', 'xes', 'sses')):
        key = word[:-2]
    elif word.endswith('s') and not word.endswith(('ss', 'us', 'is', 'ics', 'ous')):
        key = word[:-1]
    else:
        return claim
    return replace(claim, key=key)


def nominal_modifiers(claims):
    # Nested relative clauses, names, bounds, negation, and signed measures retain
    # their literal structure. Only a short common-noun modifier can change position.
    return bool(claims) and len(claims) <= 4 and all(
        c.kind == 'tool' or c.kind == 'content' and re.fullmatch(r'[a-z]+', c.text)
        and c.key not in {'and', 'or', 'but', 'if', 'that', 'who', 'which', 'each', 'all', 'per',
                          'no', 'only', 'without', 'up', 'over', 'under', 'more', 'less'}
        and c.key not in vocabulary.ACTIONS for c in claims)


def _normalize_modifier(arg):
    # "risk-based controls" and "risk based controls" carry the same two modifiers.
    # Keep names and tool spellings literal, and keep standalone hyphenated terms intact.
    words = []
    for index, claim in enumerate(arg.claims):
        if (claim.kind == 'content' and index + 1 < len(arg.claims)
                and re.fullmatch(r'[a-z]+(?:-[a-z]+)+', claim.text)):
            words.extend(replace(claim, text=s, key=s) for s in claim.text.split('-'))
        else:
            words.append(claim)
    return replace(arg, claims=tuple(words))


def _monetary_amount(claim):
    return claim.measure is not None and claim.measure.unit in MONEY


def _asset_value(args):
    obj = args[0]
    items = list(obj.claims)
    if len(items) == 1 and _monetary_amount(items[0]) and len(args) > 1:
        asset = args[1]
        if asset.relation in {'in', 'of'} and asset.claims and asset.claims[-1].key in MONETARY_HEADS:
            # "$X in revenue" keeps X on revenue. An amount in a location or
            # a date window is not a monetary object and stays a separate phrase.
            return [replace(obj, claims=(*items, *asset.claims)), *args[2:]]
    if len(items) >= 3 and items[-3].key in MONETARY_HEADS and _monetary_amount(items[-1]):
        if items[-2].key in {'totaling', 'totalling', 'worth'}:
            return [replace(obj, claims=(items[-1], *items[:-2])), *args[1:]]
    if items[-1].key in MONETARY_HEADS and len(args) > 1 and args[1].relation == 'of':
        amount = args[1].claims
        if len(amount) == 1 and _monetary_amount(amount[0]) and not any(x.measure for x in items):
            return [replace(obj, claims=(*amount, *items)), *args[2:]]
    return args


def _possessor(words):
    """Return owner and property only for an explicit possessive marker."""
    for i, c in enumerate(words[:-1]):
        if c.text.endswith(("'s", '’s')) and len(c.text) > 2:
            token = replace(c, text=c.text[:-2], key=c.key[:-2])
            return (*words[:i], token), words[i + 1:]
        if i and c.text in {"'", '’'}:
            n = i + 2 if words[i+1].key == 's' else i + 1
            if n < len(words) and (n == i + 2 or words[i-1].text.endswith('s')):
                return words[:i], words[n:]
    return (), words


def _owner(args, relational_heads):
    obj = args[0]
    owner, items = _possessor(obj.claims)
    head = items[-1].key.rsplit(' ', 1)[-1]
    if head not in relational_heads | MONETARY_HEADS | AUDIENCE_HEADS | GENITIVE_HEADS:
        return args
    remaining = args[1:]
    if owner and nominal_modifiers(owner) and head in relational_heads:
        # Common-noun ownership of a measured property has the regular of-complement
        # reading. The existing compound rule preserves its head and ordered modifiers.
        return [replace(obj, claims=items), replace(obj, relation='of', claims=owner), *remaining]
    if not owner and remaining and remaining[0].relation == 'of':
        owner, remaining = remaining[0].claims, remaining[1:]
    if len(owner) == 1 and owner[0].kind == 'named_mention':
        # Preserve exactly who owns the property. A vendor with a budget is distinct
        # from a budget for that vendor.
        return [replace(obj, claims=items), replace(obj, relation='possessor', claims=tuple(owner)), *remaining]
    return args


def _audience(args):
    obj = args[0]
    words = list(obj.claims)
    # The lexer may already have recognized an equivalent lexicalized phrase, e.g.
    # "user manuals"/"user guides". Split only a known audience and artifact.
    if words and words[-1].kind == 'content':
        parts = words[-1].key.split()
        if len(parts) == 2 and parts[0] in AUDIENCES and parts[1] in AUDIENCE_HEADS:
            token = words.pop()
            words.extend(replace(token, key=p, text=p) for p in parts)
    if words[-1].key not in AUDIENCE_HEADS:
        return args
    start = int(bool(words[0].measure))
    if start and words[0].measure.unit in {'user', 'employee'} and len(words) == 2:
        # "three user guides" counts the documents. "guides for three users" counts
        # the readers. Keep those two quantities in different slots.
        match = re.fullmatch(r'(.+) (user|employee)', words[0].text, flags=re.I)
        if match:
            number, reader = match.groups()
            count = replace(words[0], text=number, measure=replace(words[0].measure, unit=''))
            words[:1] = [count, replace(words[0], kind='content', text=reader, key=reader.lower(), measure=None)]
    prefix = words[start:-1]
    if (prefix and attributive_word(prefix[-1]).key in AUDIENCES
            and all(w.key in READER_MODIFIERS for w in prefix[:-1])):
        receiver = (*prefix[:-1], attributive_word(prefix[-1]))
        args = [replace(obj, claims=(*words[:start], words[-1])),
                replace(obj, relation='for', claims=receiver), *args[1:]]
    normalized = [args[0]]
    for arg in args[1:]:
        if (arg.relation == 'for' and arg.claims
                and all(c.key in READER_MODIFIERS for c in arg.claims[:-1])
                and attributive_word(arg.claims[-1]).key in AUDIENCES):
            reader = attributive_word(arg.claims[-1])
            arg = replace(arg, claims=(*arg.claims[:-1], reader))
            # The lexicon may register two full terms such as "user manuals" and
            # "user guides". Apply it only to that specific reader/artifact pair.
            head = normalized[0].claims[-1]
            alias = vocabulary.CANONICAL.get(reader.key + ' ' + head.key, '')
            if alias.startswith(reader.key + ' '):
                normalized[0] = replace(normalized[0], claims=(
                    *normalized[0].claims[:-1], replace(head, key=alias.split(' ', 1)[1])))
        normalized.append(arg)
    return normalized


def prepare_noun_arguments(predicate, arguments, relational_heads):
    args = [_normalize_modifier(arg) for arg in arguments]
    obj = args[0]
    if len(args) > 1 and args[1].relation == 'of' and args[1].claims and args[1].claims[0].measure:
        counted = args[1].claims
        if ([x.key for x in obj.claims] == ['total'] or
                (predicate.key in {'managed', 'oversaw'} and [x.key for x in obj.claims] == ['portfolio']
                 and counted[-1].key in PORTFOLIO)):
            args = [replace(obj, claims=counted), *args[2:]]
    args = _asset_value(args)
    args = _owner(args, relational_heads)
    return _audience(args)

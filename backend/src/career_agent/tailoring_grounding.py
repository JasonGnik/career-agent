"""Ground qualifications in the cited line, optionally citing explicit same-role attribution."""
import re
from dataclasses import replace

from .profile_projection import usable
from .tailoring_claims import QUALIFIER, extract_claims
from .tailoring_grammar import PERSONNEL, TRANSFORM
from .tailoring_relatives import QUANTIFIED, existential_antecedent, relative_proof
from .tailoring_entailment import clause_errors
from .tailoring_keywords import TOOLS, mentions
from .tailoring_vocabulary import replacements_for
from .writing import numeric_values

PUBLIC_PREFIXES = ('identity.', 'profile.headline', 'profile.summary', 'experience.',
                   'skills.', 'education.', 'certifications.', 'languages.')
ROLE_FIELDS = ('title', 'company', 'start', 'end', 'dates')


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


def role_attribution_facts(bullet_key, lookup):
    role, sep, _ = bullet_key.partition('.bullet.')
    if not sep or not role.startswith('experience.'):
        return []
    return [row for field in ROLE_FIELDS for row in lookup(role + '.' + field) or ()]


def wording_options(fact):
    """Small examples for the writer. The complete decision belongs to the matcher."""
    value = fact['value']
    yield value
    if fact_kind(fact['key']) == 'qualification':
        first, space, rest = value.partition(' ')
        if space:
            for term in replacements_for(first):
                yield term.capitalize() + space + rest


def _claim(kind, text, ids):
    return dict(kind=kind, text=text, fact_ids=ids, grounded=True)


def _literal_claims(value, kind, ids):
    # Preserve PR4's smaller highlights for an exact observation. The full verbatim
    # statement already certifies relationships even when its grammar is unfamiliar.
    claims = [_claim(kind, value, ids)]
    if kind == 'qualification':
        claims.extend(_claim('metric', n, ids) for n in sorted(numeric_values(value)))
        claims.extend(_claim('tool', t, ids) for t in TOOLS if mentions(value, t))
        for name in re.findall(r'(?<![\w.])(?:[A-Z][a-zA-Z0-9+#.-]*(?: [A-Z][a-zA-Z0-9+#.-]*)*)', value):
            name = name.rstrip('.')
            if name and not value.startswith(name) and name.casefold() not in {t.casefold() for t in TOOLS}:
                claims.append(_claim('named_mention', name, ids))
    return claims


def _role_slots(fact, role_facts):
    # Join on the primary role key as well as scope. A title/company/date can appear
    # only in its attribution slot, never as a metric, predicate or borrowed tool.
    role, sep, _ = fact['key'].partition('.bullet.')
    if not sep:
        return {}
    slots = {}
    for row in role_facts:
        parent, _, field = row['key'].rpartition('.')
        if (parent == role and row.get('scope') == fact.get('scope') and field in ROLE_FIELDS
                and usable(row) and isinstance(row['value'], str) and row['value'].strip()):
            slots.setdefault(field, {}).setdefault(row['value'], []).append(row['id'])
    # Conflicting dates or role names require their own resolution.
    return {field: next(iter(values.items())) for field, values in slots.items() if len(values) == 1}


def _attribution(text, slots):
    """Recognize literal prefix/suffix templates. Return the remaining work and its citations."""
    templates = [('As {title} at {company}', ('title', 'company')),
                 ('As {title}', ('title',)), ('At {company}', ('company',)),
                 ('From {start} to {end}', ('start', 'end')), ('During {dates}', ('dates',))]
    cited = []
    body = text.strip().removesuffix('.')
    for template, fields in templates:
        if not all(field in slots for field in fields):
            continue
        phrase = template.format(**{field: slots[field][0] for field in fields})
        if body.casefold().startswith(phrase.casefold() + ', '):
            body = body[len(phrase) + 2:]
        elif body.casefold().endswith(' ' + phrase.casefold()):
            body = body[:-len(phrase) - 1]
        else:
            continue
        for field in fields:
            value, ids = slots[field]
            cited.append(_claim({'company': 'employer', 'title': 'title'}.get(field, 'date'), value, ids))
    return body, cited


def _actions(clause):
    yield clause
    if clause.result:
        yield clause.result


def _event_errors(proposed, observed):
    errors = clause_errors(proposed, observed)
    if errors and not proposed.result and observed.result:
        # Project an explicitly achieved outcome only when no other actor, measured
        # population, temporal restriction or scope of responsibility is lost.
        attributable = (observed.predicate.key in {'built', 'implemented', 'created', 'developed'}
                        or observed.predicate.kind in {'action', 'direction'})
        if (attributable and not PERSONNEL.search(observed.text) and not QUALIFIER.search(observed.text)
                and all(a.relation in {'object', 'instrument'} for a in observed.arguments)):
            outcome_errors = clause_errors(proposed, observed.result)
            if not outcome_errors:
                return []
            # An executed workflow can be named as the means of its own cited
            # result. Never transfer the performance of something merely reviewed.
            if (observed.predicate.key in TRANSFORM and len(observed.arguments) == 1
                    and observed.arguments[0].relation == 'object'):
                patient = observed.arguments[0]
                for method in proposed.arguments:
                    if method.relation in {'with', 'instrument'}:
                        proof = replace(observed.result, arguments=(*observed.result.arguments,
                                        replace(patient, relation=method.relation)))
                        if not clause_errors(proposed, proof):
                            return []
    if proposed.result:
        if observed.result:
            errors.extend(clause_errors(proposed.result, observed.result))
        else:
            errors.append(f"'{proposed.result.text}' is not a cited result of '{proposed.text}'.")
    return errors


def _action_claims(action, fid):
    if action.effort:
        # The normalized verb names a purpose here. Display the collaboration
        # as cited rather than highlighting its intended outcome as completed.
        yield _claim('scope', action.text, fid)
    elif action.predicate:
        yield _claim(action.predicate.kind, action.predicate.text, fid)
    for argument in action.arguments:
        for atom in argument.claims:
            claim = _claim(atom.kind, atom.text, fid)
            if atom.measure:
                claim['reason'] = f"The cited fact supports '{action.text}'."
            yield claim


def _completed_antecedent(source):
    """A completed transitive action on an artifact entails the less detailed action."""
    head = existential_antecedent(source)
    if not head or QUALIFIER.search(head) or QUANTIFIED.search(head):
        return ()
    events = extract_claims(head)
    if len(events) != 1:
        return ()
    event, = events
    if (not event.predicate or event.result or event.predicate.key not in {
            'archived', 'assembled', 'audited', 'built', 'catalogued', 'collected', 'compiled',
            'created', 'designed', 'documented', 'filed', 'installed', 'maintained', 'organized',
            'prepared', 'printed', 'processed', 'produced', 'published', 'reviewed', 'tested', 'wrote'}
            or len(event.arguments) != 1 or event.arguments[0].relation != 'object'):
        return ()
    obj = event.arguments[0].claims
    if not obj or any(c.kind not in {'content', 'tool'} or c.key in {'or', 'and', 'but'} for c in obj):
        return ()
    return events


def _check(text, fact, role_facts):
    fid = [fact['id']]
    body, claims = _attribution(text, _role_slots(fact, role_facts))
    source = fact['value']
    if proof := relative_proof(source, body):
        source, body, relative = proof
        claims.append(_claim('qualification', relative, fid))
    source_clauses = extract_claims(source)
    flags = []
    if (len(source_clauses) > 1 and any(clause.predicate is None for clause in source_clauses)
            and body.removesuffix('.') != source.removesuffix('.')):
        flags.append(f"'{text}' needs the complete cited statement to preserve its context.")
    proposed_clauses = extract_claims(body, evidence=source_clauses)
    employers = {c['text'] for c in claims if c['kind'] == 'employer'}
    if employers:
        retained = {arg for event in proposed_clauses for action in _actions(event)
                    for arg in action.arguments if arg.relation == 'at'}
        source_places = (a for event in source_clauses for action in _actions(event)
                         for a in action.arguments if a.relation == 'at')
        for place in source_places:
            company = ' '.join(c.text for c in place.claims)
            if place not in retained and company not in employers:
                flags.append(f"'{company}' is the explicit attribution in the cited bullet.")
    for proposed in proposed_clauses:
        attempts = [_event_errors(proposed, observed) for observed in source_clauses]
        if not proposed.result and attempts and all(attempts) and len(source_clauses) == 1:
            attempts.extend(_event_errors(proposed, action) for action in _completed_antecedent(source))
        errors = min(attempts, key=len) if attempts else ['There is no cited qualification.']
        if errors:
            flags.extend(errors)
            claims.append(dict(kind='qualification', text=proposed.text, fact_ids=[], grounded=False,
                               reason=errors[0]))
        else:
            for action in _actions(proposed):
                claims.extend(_action_claims(action, fid))
    if flags and not any(not c['grounded'] for c in claims):
        claims.append(dict(kind='qualification', text=text, fact_ids=[], grounded=False, reason=flags[0]))
    if not any(c['fact_ids'] == fid for c in claims) and not flags:
        flags.append('There is no qualification in the proposed wording.')
    return claims, flags


def ground_qualification(text, fact_rows, *, role_facts=()):
    """Each proposed clause must follow from one primary observation, with its own citations."""
    sources = [f for f in fact_rows if f['key'].startswith(PUBLIC_PREFIXES) and usable(f)
               and isinstance(f['value'], str)]
    exact = [f for f in sources if f['value'] == text]
    if exact:
        ids = list(dict.fromkeys(f['id'] for f in exact))
        return dict(grounded=True, fact_ids=ids, claims=_literal_claims(text, fact_kind(exact[0]['key']), ids),
                    flags=[])
    # A stand-alone skill is a single atom. Its whole value may move along a registered
    # edge; substrings of multiword skills cannot vouch for a proposed qualification.
    skill_ids = [f['id'] for f in sources if fact_kind(f['key']) == 'skill'
                 and any(term.casefold() == text.casefold() for term in replacements_for(f['value']))]
    if skill_ids:
        return dict(grounded=True, fact_ids=skill_ids, claims=[_claim('skill', text, skill_ids)], flags=[])
    attempts = [_check(text, f, role_facts) for f in sources if fact_kind(f['key']) == 'qualification']
    if attempts:
        claims, flags = min(attempts, key=lambda result: len(result[1]))
    else:
        reason = (f"'{text}' does not match the cited field." if sources else
                  'There is no active, sufficiently confident fact for this claim.')
        flags = [reason]
        claims = [dict(kind='qualification', text=text, fact_ids=[], grounded=False, reason=reason)]
    ids = list(dict.fromkeys(i for c in claims for i in c['fact_ids'])) if not flags else []
    # A reason about bare punctuation (e.g. "','") names no claim a reviewer can check.
    named = [f for f in flags if not re.match(r"'\W*' ", f)]
    return dict(grounded=not flags, fact_ids=ids, claims=claims, flags=list(dict.fromkeys(named or flags)))

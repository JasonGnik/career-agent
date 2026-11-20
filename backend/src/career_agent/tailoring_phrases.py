"""Normalize a few productive noun constructions without treating nouns as interchangeable."""

from dataclasses import replace

from . import tailoring_vocabulary as vocabulary
from .tailoring_actions import FREQUENCIES
from .tailoring_nominals import (
    AUDIENCES, GENITIVE_HEADS, MONETARY_HEADS, attributive_word, nominal_modifiers, prepare_noun_arguments,
)


# Only relational heads license "rate of replies" -> "reply rate". Keep the head and
# modifier order: an approval rate and a rate approval denote different things.
MEASURE_HEADS = frozenset("""
accuracy availability capacity complexity consumption cost costs count counts coverage
delay density depth downtime duration efficiency frequency growth length level levels lifetime
load performance price prices quality quantity rate rates reliability size speed time
throughput turnaround uptime usage utilisation utilization value volume weight width
""".split())
ALLOCATION_HEADS = {'budget', 'budgets', 'funding', 'spending'}
CADENCE = FREQUENCIES.keys()
LEADERSHIP = {'led', 'managed', 'headed', 'directed', 'supervised', 'coached', 'mentored'}
# A count of artifacts under the same action ("managed four projects") is not headcount.
PERSON_ROLES = frozenset("""
accountants administrators advisors agents analysts architects associates auditors
consultants contractors coordinators designers developers directors editors employees
engineers executives interns managers marketers members operators people planners
professionals recruiters representatives researchers scientists specialists staff
technicians trainees volunteers workers writers
""".split())
ROLE_FIELDS = frozenset("""
account application commercial cross customer data design engineering field finance functional marketing
operations product project quality research sales security service software support technical
""".split())


def _relational_object(args):
    obj = args[0]
    items = list(obj.claims)
    head = items[-1].key.rsplit(' ', 1)[-1]
    if head not in MEASURE_HEADS | ALLOCATION_HEADS | GENITIVE_HEADS:
        return args
    rest = list(args[1:])
    # A leading cadence describes the budget itself. A cadence inside its purpose
    # ("for weekly events") describes those events and must stay in that phrase.
    cadence = []
    if head in ALLOCATION_HEADS:
        if items[0].key in CADENCE:
            cadence.append(items.pop(0))
        if len(items) > 1 and items[0].measure and items[1].key in CADENCE:
            cadence.append(items.pop(1))
    start = int(bool(items[0].measure))
    modifiers = items[start:-1]
    if modifiers and not nominal_modifiers(modifiers):
        return args
    relation = 'for' if head in ALLOCATION_HEADS else 'of'
    if (rest and rest[0].relation == relation and nominal_modifiers(rest[0].claims)
            and all(c.key not in CADENCE for c in rest[0].claims)):
        # "$X training budget for field teams" keeps the amount on budget. Only
        # adjacent phrases attach here; "by 40% of reports" never changes the patient.
        modifiers = [*rest.pop(0).claims, *modifiers]
    normalized = (*items[:start], *cadence, *map(attributive_word, modifiers), items[-1])
    return [replace(obj, claims=normalized), *rest]


def _team_arguments(args):
    obj = args[0]
    explicit = (obj.claims[-1].key in {'team', 'group'} and all(c.key in ROLE_FIELDS for c in obj.claims[:-1])
                and len(args) > 1 and args[1].relation == 'of')
    members = args[1].claims if explicit else obj.claims
    if not members:
        return args
    count, *words = members
    if not count.measure or count.measure.bound or count.measure.value != int(count.measure.value):
        return args
    role = obj.claims[:-1] if explicit else ()
    if count.measure.unit in {'people', 'employee'}:
        if count.measure.unit == 'employee':
            role += (replace(count, kind='content', text='employees', key='employees', measure=None),)
    elif count.measure.unit:
        return args
    else:
        if words and words[0].key == '-':
            words = words[1:]
            if not words or words[0].key not in {'person', 'member'}:
                return args
        if words and words[0].key in {'person', 'member'}:
            # "five-person design team" describes a function; the team may include
            # people in multiple occupations. Preserve the field exactly as written.
            words.pop(0)
            while words and words[0].key in ROLE_FIELDS:
                role += (words.pop(0),)
            if not words or words.pop(0).key not in {'team', 'group'}:
                return args
        else:
            # A recognized occupation supplies the head. Unfamiliar lower-case
            # specialties must survive as complete, ordered noun modifiers.
            role_end = next((i for i, c in enumerate(words[:5]) if c.key in PERSON_ROLES), None)
            if role_end is not None and (not role_end or nominal_modifiers(words[:role_end])):
                role += tuple(words[:role_end])
                words = words[role_end:]
                person = words.pop(0)
                if person.key not in {'people', 'members'}:
                    role += (person,)
            elif not explicit or words and words[0].key not in vocabulary.GERUNDS:
                return args
    rest = list(args[2:] if explicit else args[1:])
    if (not role and not words and rest and rest[0].relation == 'of' and rest[0].claims
            and rest[0].claims[-1].key in PERSON_ROLES
            and (len(rest[0].claims) == 1 or nominal_modifiers(rest[0].claims[:-1]))):
        role = rest.pop(0).claims
    if words:
        # "five engineers migrating billing" keeps the project under team leadership.
        # An unknown continuation, e.g. "five engineers OR designers", stays literal.
        action = vocabulary.GERUNDS.get(words[0].key)
        if not action:
            return args
        task = (replace(words[0], key=action), *words[1:])
    elif (rest and rest[0].relation == 'to' and rest[0].claims
          and rest[0].claims[0].key in vocabulary.INFINITIVES):
        verb, *tail = rest.pop(0).claims
        task = (replace(verb, key=vocabulary.INFINITIVES[verb.key]), *tail)
    else:
        task = ()
    size = replace(count, kind='metric', measure=replace(count.measure, unit='people'))
    normalized = [replace(obj, relation='team size', claims=(size,))]
    if role:
        # Unknown modifiers can mark hypothetical or former roles. Permit comparing
        # the whole specialty, but do not discard an unclassified qualifier.
        needs_qualifier = any(c.key not in ROLE_FIELDS | PERSON_ROLES for c in role)
        relation = 'qualified team role' if needs_qualifier else 'team role'
        normalized.append(replace(obj, relation=relation, claims=role))
    if task:
        normalized.append(replace(obj, relation='team task', claims=task))
    return [*normalized, *rest]


def normalize_arguments(predicate, arguments):
    """Canonicalize the internal structure of the direct object before adjunct matching."""
    if not arguments or arguments[0].relation != 'object' or not arguments[0].claims:
        return tuple(arguments)
    args = prepare_noun_arguments(predicate, arguments, MEASURE_HEADS)
    if predicate.key in LEADERSHIP:
        args = _team_arguments(args)
    if args[0].relation == 'object':
        args = _relational_object(args)
        if (predicate.key in {'built', 'designed'} and sum(a.relation == 'to' for a in args) == 1
                and all(a.relation in {'object', 'to', 'instrument'} for a in args)):
            # "to support X" is an intended use of the artifact, not a claim that the
            # candidate personally supported X. A second recipient could instead be
            # the actor, as in "for apprentices to support customers".
            args = [replace(arg, relation='for', claims=arg.claims[1:])
                    if arg.relation == 'to' and len(arg.claims) > 1
                    and arg.claims[0].key in {'serve', 'support'}
                    else arg for arg in args]
    return tuple(args)


_ARTIFACTS = frozenset("""
application applications brief briefs chart charts checklist checklists curriculum dashboard dashboards
diagram diagrams document documents documentation form forms framework frameworks guide guides
handbook handbooks interface interfaces manual manuals map maps model models plan plans
platform platforms playbook playbooks presentation presentations process processes protocol protocols
reference references report reports routine routines rubric rubrics script scripts slides study studies
system systems template templates
tool tools toolkit toolkits tutorial tutorials workflow workflows worksheet worksheets
""".split())
_TOPIC_HEADS = {'report', 'reports', 'chart', 'charts', 'diagram', 'diagrams', 'map', 'maps',
               'model', 'models', 'summary', 'summaries', 'documentation'}
_GUIDANCE = {'guide', 'guides', 'introduction', 'introductions', 'reference', 'references',
             'tutorial', 'tutorials'}
_RESTRICTIVE_MODIFIERS = {
    'fictional', 'hypothetical', 'imaginary', 'mock', 'proposed', 'prospective', 'sample',
    'simulated', 'synthetic', 'test', 'trial', 'pretend', 'placeholder', 'former', 'potential',
}
# These verbs identify a written/compiled work, even when its head is new to
# the vocabulary. "Prepared X", for example, could instead describe a person.
_RECORD_ACTIONS = {'compiled', 'documented', 'edited', 'published', 'wrote'}
# A file or table has a native storage platform. An instruction manual's
# subject, by contrast, doesn't follow from the software it was written in.
_DIGITAL_HEADS = {
    'board', 'chart', 'dashboard', 'database', 'dataset', 'diagram', 'directory',
    'document', 'file', 'folder', 'form', 'page', 'presentation', 'sheet',
    'slide', 'spreadsheet', 'table', 'template', 'workbook', 'worksheet',
}
_EVENT_HEADS = {'appointment', 'delivery', 'event', 'meeting', 'order', 'request', 'session',
                'transaction', 'trip', 'visit', 'workshop'}


def _participant(claim):
    word = attributive_word(claim).key
    return (word in vocabulary.SENIORITY | AUDIENCES
            or claim.key in PERSON_ROLES or word + 's' in PERSON_ROLES
            or word in {'company', 'team', 'department', 'group', 'organization', 'owner', 'friend'})


def _takes_patient(parent):
    if parent in vocabulary.GERUNDS or (parent, 'of') in vocabulary.NOMINAL_WORK:
        return True
    # Action nouns such as "shipment" and "deployment" retain the verb's
    # patient. Require a known verb stem, not just a noun with this ending.
    noun = parent.removesuffix('s')
    if noun.endswith('ment'):
        stem = noun[:-4]
        return stem in vocabulary.INFINITIVES or stem + 'e' in vocabulary.INFINITIVES
    return False


def _licensed_complement(parent, child, written_work=False):
    tokens = child.claims
    if child.relation == 'possessor':
        return len(tokens) == 1 and tokens[0].kind == 'named_mention'
    if not nominal_modifiers(tokens) or any(c.key in CADENCE for c in tokens):
        return False
    if child.relation == 'of':
        return (parent in _TOPIC_HEADS | GENITIVE_HEADS | MEASURE_HEADS
                or _takes_patient(parent) or written_work and not _participant(tokens[-1]))
    if child.relation == 'to':
        # A guide to a topic can take that topic as its noun modifier. "Sent X to Y"
        # is a recipient edge, and "to build X" is an embedded action; keep them intact.
        return parent in _GUIDANCE and tokens[0].key not in vocabulary.INFINITIVES
    if child.relation == 'on':
        # "A report on uptime" names its subject. "A report on paper" can name a
        # medium and "a report on Tuesday" a date. Do not retype either as a topic.
        return parent in _TOPIC_HEADS and tokens[-1].key in MEASURE_HEADS
    if child.relation == 'for' and (parent in _ARTIFACTS | ALLOCATION_HEADS or written_work):
        # The intended reader of a document might not own, produce or be the
        # subject of it. The separate audience grammar handles licensed reader slots.
        head = attributive_word(tokens[-1]).key
        if written_work and parent not in _ARTIFACTS | ALLOCATION_HEADS:
            # An unfamiliar work head doesn't identify which of several "for"
            # senses applies. The complement must independently name a topic;
            # a forecast for a hospital needn't forecast hospital activity.
            if head not in _EVENT_HEADS | MEASURE_HEADS | MONETARY_HEADS and not _takes_patient(head):
                return False
        return not _participant(tokens[-1])
    return False


def _purpose_modifier(parent, child, desired):
    """A tool to assess requests can be a request assessment tool. Keep requests as patient."""
    terms = child.claims
    if (parent not in _ARTIFACTS or child.relation != 'to' or len(terms) < 2
            or not nominal_modifiers(terms[1:])):
        return ()
    action = vocabulary.INFINITIVES.get(terms[0].key)
    if action:
        for c in desired:
            if vocabulary.GERUNDS.get(c.key) == action or vocabulary.NOMINAL_WORK.get((c.key, 'of')) == action:
                return (*map(attributive_word, terms[1:]), replace(terms[0], key=c.key))
    return ()


def _destination_layout(proposed, observed):
    """A geographic description can modify the endpoint of a transfer."""
    if (observed.predicate.key not in {'delivered', 'distributed', 'routed', 'sent', 'shipped', 'transferred'}
            or len(observed.arguments) < 3):
        return
    destination, location = observed.arguments[-2:]
    if (destination.relation != 'to' or location.relation != 'in' or not destination.claims
            or not any(a.relation == 'to' for a in proposed.arguments)
            or attributive_word(destination.claims[-1]).key not in {
                'branch', 'center', 'depot', 'facility', 'office', 'outlet', 'site', 'store', 'warehouse'}
            or len(location.claims) != 2 or location.claims[-1].key not in {'area', 'district', 'region', 'zone'}
            or location.claims[0].key not in {'central', 'coastal', 'eastern', 'northern', 'southern', 'western'}):
        return
    # Only the final, specific place qualifies the physical destination. An
    # office used as a container, a starting point or a tool has another role.
    n = int(bool(destination.claims[0].measure))
    combined = (*destination.claims[:n], *location.claims, *destination.claims[n:])
    yield (*observed.arguments[:-2], replace(destination, claims=combined))


def alternative_argument_layouts(proposed, observed):
    """Offer bounded, directional readings of an explicit source phrase as one compound."""
    if not proposed.arguments or not observed.arguments:
        return
    yield from _destination_layout(proposed, observed)
    desired, source = proposed.arguments[0], observed.arguments[0]
    if (desired.relation != 'object' or source.relation != 'object' or not desired.claims
            or not source.claims or desired.claims[-1].key != source.claims[-1].key):
        return
    head = source.claims[-1].key
    written_work = (observed.predicate.key in _RECORD_ACTIONS and source.claims[-1].kind == 'content'
                    and not _participant(source.claims[-1]))
    digital = (attributive_word(source.claims[-1]).key in _DIGITAL_HEADS
               and observed.predicate.key in _RECORD_ACTIONS | {
                   'assembled', 'built', 'configured', 'designed', 'maintained', 'organized', 'updated'})
    if not (written_work or digital or head in _ARTIFACTS | GENITIVE_HEADS | MEASURE_HEADS | ALLOCATION_HEADS | _GUIDANCE):
        return
    offset = int(bool(source.claims[0].measure))
    prefix, patient = source.claims[:offset], source.claims[offset:]
    if not patient or any(c.measure for c in patient):
        return

    # A named software/field modifier can disappear from an unqualified creation
    # claim ("wrote a Python script" entails "wrote a script"). Measured impact
    # or simulation scope retains its original object.
    if (not observed.result and observed.predicate.key in {'built', 'designed', 'wrote', 'produced'}
            and not any(c.measure for a in observed.arguments[1:] for c in a.claims)
            and len(patient) > 1 and not any(c.key in _RESTRICTIVE_MODIFIERS for c in patient)):
        if patient[0].kind == 'tool':
            yield (replace(source, claims=(*prefix, *patient[1:])), *observed.arguments[1:])
        elif all(c.key in ROLE_FIELDS for c in patient[:-1]):
            yield (replace(source, claims=(*prefix, patient[-1])), *observed.arguments[1:])

    # "checklist for review of records" -> "record review checklist". Consume
    # complete adjacent children only. The next attachment is to the previous
    # child's head; never rearrange the words of either noun phrase.
    compound = ()
    outer = int(patient[0].key in CADENCE and len(patient) > 1)
    for i, child in enumerate(observed.arguments[1:4], start=1):
        modifiers = _purpose_modifier(head, child, desired.claims)
        if (i == 1 and digital and child.preposition in {'in', 'on'}
                and len(child.claims) == 1 and child.claims[0].kind == 'tool'):
            modifiers = child.claims
        if not modifiers:
            if not _licensed_complement(head, child, i == 1 and written_work):
                break
            modifiers = tuple(attributive_word(c) for c in child.claims)
        compound = (*modifiers, *compound)
        # The complete compound modifies the artifact inside its cadence.
        # "Weekly review of cases" -> "weekly case review". Cadence in the
        # complement itself cannot move, since it might describe the cases.
        terms = (*prefix, *patient[:outer], *compound, *patient[outer:])
        yield (replace(source, claims=terms), *observed.arguments[i+1:])
        head = child.claims[-1].key

"""Turn explicit posting clauses into scoped, offline interview questions."""
import re

from .postings import requirement_excerpt
from .profile_import import INSTRUCTION
from .profile_projection import usable
from .tailoring_keywords import mentions


GATE = re.compile(
    r'\b(?:travel(?! (?:industry|booking|platform|software|expense|agency))|relocat\w*|sponsor\w*|visa|citizen\w*|residency|work permits?|'
    r'work (?:eligibility|authori[sz]ation)|authori[sz](?:ed|ation) to work|(?:right|eligib\w*|permission) to work|'
    r'background (?:checks?|screening)|drug (?:test\w*|screen\w*)|clearance|'
    r'licen[cs](?:e[ds]?|ure)|(?:located|based|reside|live) (?:in|within)|'
    r'(?:commut(?:e|ing)|on[- ]?site|hybrid(?! (?:cloud|system|model|application)))|bachelor\w*|master.s degree|degree|diploma)\b', re.I)
CREDENTIAL = re.compile(r'\b(?:CPA|RN|PE|CDL|clearance|licen[cs](?:e[ds]?|ure)|'
                        r'certified public accountant|registered nurse|professional engineer)\b', re.I)
PREFIX = re.compile(r'^(?:(?:must have|required|demonstrated|prior|hands-on|strong|proven)\s+|'
                    r'(?:\d+\+? years? (?:of )?)?(?:experience|knowledge|proficiency|familiarity|expertise)'
                    r'\s+(?:using|working with|with|in|of)\s+)+', re.I)


def _label(text):
    text = PREFIX.sub('', ' '.join(text.split()).strip(' •\t-'))
    return re.sub(r'\s+(?:(?:is )?required|experience|proficiency|skills?)\.?$', '', text, flags=re.I).rstrip(' .:;')


def explicit_must_clauses(description):
    """Read marked requirements in saved posting prose when no extracted clauses exist."""
    clauses = []
    required_list = False
    for line in requirement_excerpt(description).splitlines():
        if re.fullmatch(r'(?:minimum |basic |required |mandatory )?(?:qualifications|requirements)\s*:?', line, re.I):
            required_list = True
            continue
        bullet = re.match(r'^[-*•]\s*(.+)', line)
        if not bullet:
            required_list = False
        for sentence in re.split(r'(?<=[.!?])\s+', bullet[1] if bullet else line):
            if (required_list or re.match(r'^(?:must have\b|required\s*:)', sentence, re.I)
                    or re.search(r'\brequired\.?$', sentence, re.I)):
                name = re.sub(r'^required\s*:\s*', '', sentence, flags=re.I)
                if not re.search(r'\b(?:no|not|preferred|optional)\b', sentence, re.I):
                    clauses.append(dict(name=name, quote=sentence))
    return clauses


def _normalize(text):
    text = re.sub(r'\bRESTful\b', 'REST', text, flags=re.I)
    return re.sub(r'\bAPIs\b', 'API', ' '.join(text.split()), flags=re.I).casefold()


def topic_id(label):
    text = _normalize(label).replace('++', ' plus plus ').replace('#', ' sharp ').replace('.net', ' dotnet ')
    return re.sub(r'[^\w]+', '_', text).strip('_')


def _clauses(postings):
    for posting in postings:
        for clause in posting.get('must', ()):
            name = _label(clause.get('name') or clause['quote'])
            quote = clause['quote'].strip()
            # Short literal clauses can identify a more precise topic than an extraction label.
            quoted = _label(quote)
            if (quoted and len(quoted.split()) <= 3 and
                    not re.search(r'\b(?:and|or|experience|required)\b', quoted, re.I)
                    and mentions(_normalize(quoted), _normalize(name))):
                name = quoted
            if (name and len(name) <= 180 and quote and not INSTRUCTION.search(name + ' ' + quote)
                    and not re.search(r'\b(?:not required|nice[- ]to[- ]have|preferred)\b', quote, re.I)):
                yield posting, name, quote, clause.get('supporting_fact_ids', ())


def posting_licenses(postings):
    # Preserve jurisdiction, level, and alternatives even when the extracted name is just “RN”.
    return [_label(quote) if CREDENTIAL.search(quote) else name for _, name, quote, _ in _clauses(postings)
            if CREDENTIAL.search(name + ' ' + quote)]


def affirmed_term(value):
    """A yes to an alternative does not attest to each individual skill in it."""
    term = value.get('term', '')
    return term if value.get('experienced') is True and not re.search(r'\bor\b|/', term, re.I) else ''


def experience_texts(facts):
    for f in facts:
        if not usable(f):
            continue
        key, value = f['key'], f['value']
        if key.startswith(('fact_gap.', 'skill_evidence.')) and isinstance(value, dict) and value.get('description'):
            yield value['description']
            if term := affirmed_term(value):
                yield term
        elif key.startswith('stories.') and isinstance(value, dict):
            yield from (text for text in value.values() if isinstance(text, str))
        elif isinstance(value, str) and ('.bullet.' in key or key.endswith('.title') or
                key.startswith(('skills.', 'profile.', 'stories.', 'certifications.', 'education.', 'languages.'))):
            yield value


def fact_gap_questions(facts, postings, *, limit=6):
    """Count distinct saved posting identities. Insertion order breaks frequency ties."""
    evidence = [_normalize(text) for text in experience_texts(facts)]
    active_ids = {f['id'] for f in facts if 'id' in f and usable(f)}
    answered = {f['key'] for f in facts if f['key'].startswith('fact_gap.') and
                (usable(f) or f['status'] in ('declined', 'conflict') or
                 (f['status'] == 'active' and f.get('source_ref', '').endswith('.detail')))}
    weak = {f['key'] for f in facts if f['status'] == 'active' and f['key'] not in answered}
    clusters = {}
    for posting, name, quote, cited_ids in _clauses(postings):
        if GATE.search(name + ' ' + quote) or CREDENTIAL.search(name + ' ' + quote):
            continue
        key = 'fact_gap.' + topic_id(name)
        if active_ids.intersection(cited_ids):
            answered.add(key)
        if key in answered or key == 'fact_gap.':
            continue
        # A complete phrase (or an explicit alternative) is stronger than a shared generic word.
        terms = re.split(r'\s+or\s+', _normalize(name))
        terms.append(_normalize(_label(quote)))
        if any(mentions(source, term) for term in terms if term for source in evidence):
            answered.add(key)
            continue
        _, sources = clusters.setdefault(key, (name, {}))
        identity = posting.get('identity') or posting['id']
        sources.setdefault(identity, dict(identity=identity, title=posting.get('title', ''),
                                         company=posting.get('company', ''), quote=quote))
    questions = []
    for key, (name, sources) in sorted(clusters.items(), key=lambda item: -len(item[1][1])):
        if key in answered:
            continue
        prompt = (f'Where did you work with {name}, and what did you do?' if key in weak else
                  f'Have you worked with {name}? If yes, say where and what you did.')
        questions.append(dict(id=key + ('.detail' if key in weak else ''), category='fact_gap', term=name,
                              prompt=prompt, needs_clarification=key in weak, postings=list(sources.values())))
    return questions[:limit]

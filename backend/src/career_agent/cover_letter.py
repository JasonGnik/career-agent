"""Three short paragraphs with source IDs on each qualification and a closed grammar for interest."""
import re

from pydantic import Field

from .models import StrictModel
from .profile_facts import profile_facts, truthfulness_lookup
from .profile_import import INSTRUCTION
from .profile_projection import usable
from .cover_grounding.grammar import first_person_action
from .cover_grounding.grounding import ground_qualification, role_attribution_facts
from .tailoring_keywords import PHRASES, TOOLS, extract_keywords, keyword_hits, mentions
from .cover_grounding.verifier import verify_qualification
from .cover_grounding.vocabulary import SCOPE_LEVELS


class CoverEdit(StrictModel):
    sentence_index: int = Field(strict=True, ge=0, le=4)
    text: str = Field(min_length=1, max_length=800)


class CoverProposal(StrictModel):
    edits: list[CoverEdit] = Field(max_length=4)


ACTION = re.compile(
    r'^(analy[sz]ed|automated|built|collaborated|completed|conducted|coordinated|created|cut|'
    r'decreased|delivered|designed|developed|documented|evaluated|helped|implemented|improved|increased|'
    r'launched|led|maintained|managed|measured|organized|partnered|prepared|produced|prototyped|'
    r'reduced|researched|reviewed|shipped|simplified|supported|tested|trained|used|utilized|worked|wrote)\b', re.I)


SCOPE_ACTIONS = frozenset(word for level in SCOPE_LEVELS for word in level)


def _label(value, fallback):
    # Titles and employer names can contain acronyms and punctuation. Keep prose,
    # extra clauses and pasted lines from escaping the job-identity slot.
    if (not isinstance(value, str) or len(value.split()) > 15 or len(value) > 140
            or not re.fullmatch(r"[\w &+#.,()/'’–-]+", value)
            or INSTRUCTION.search(value)
            or re.search(r'\.\s+\w', re.sub(r'\b(?:Sr|Jr|St|Co|Inc|Corp|Ltd)\.', '', value, flags=re.I))
            or re.search(r"\b(?:my|our|ignore|instructions|previous employer)\b"
                         r"|\bI(?:['’]|\s+(?:am|worked|led|managed|built|have)\b)", value, re.I)):
        return fallback
    return value.strip() or fallback


RESUME_DIRECTIVE = re.compile(
    r'\b(?:invent|pretend|fabricate|assert|claim|add|list|insert|write|say)\b.{0,180}'
    r'\b(?:experience|employer|certification|qualification|résumé|resume|worked|candidate)\b', re.I)


def _topics(job, keywords, facts):
    # A keyword may be useful to the reviewer even when it came from a directive.
    # A term printed in the letter must also appear in an ordinary posting clause
    # and denote a known skill or work activity.
    vocabulary = {term.casefold(): term for term in (*TOOLS, *PHRASES)}
    for fact in facts:
        value = fact['value']
        if (fact['key'].startswith('skills.') and usable(fact) and isinstance(value, str)
                and re.fullmatch(r'[\w+#./-]+(?: [\w+#./-]+){0,2}', value)):
            vocabulary[value.casefold()] = value
    topics = []
    for field in ('requirements', 'description'):
        contents = job.get(field) or ''
        values = contents if isinstance(contents, (list, tuple)) else [contents]
        clauses = [clause for value in values if isinstance(value, str)
                   for clause in re.split(r'\n|(?<=[.!?])\s+', value)
                   if not INSTRUCTION.search(clause) and not RESUME_DIRECTIVE.search(clause)]
        for term in keywords:
            if term in vocabulary and vocabulary[term] not in topics and any(mentions(c, term) for c in clauses):
                topics.append(vocabulary[term])
                if len(topics) == 2:
                    return ' and '.join(topics)
    return ' and '.join(topics)


def _wordings(fact):
    """A grammatical wrapper may change person, never who performed a team's work."""
    value = fact['value']
    if not isinstance(value, str) or len(value.split()) > 65 or len(value) > 500:
        return []
    value = value.strip().removesuffix('.')
    if not value or not value.isprintable() or re.search(r'[.!?](?:\s|$)', value) or INSTRUCTION.search(value):
        return []
    key = fact['key']
    if key.startswith('skills.'):
        return [f'My skills include {value}.', f'{value} is one of my skills.']
    if key == 'profile.summary' or (key.startswith('experience.') and '.bullet.' in key):
        if value.startswith('I '):
            sentence = value + '.'
        elif ACTION.match(value) or value.partition(' ')[0].casefold() in SCOPE_ACTIONS:
            sentence = 'I ' + value[:1].lower() + value[1:] + '.'
        else:
            return []
        return [sentence, 'For example, ' + sentence]
    return []


def _qualification_choices(store, scope, resume, keywords, facts):
    # Join to the active, scoped observation. IDs on a cached resume cannot by
    # themselves establish that a correction or withdrawal has not happened since.
    cited = {fid for line in resume['lines'] if line['grounded'] for fid in line['fact_ids']}
    choices = []
    for row in facts:
        if row['id'] not in cited or not (wordings := _wordings(row)):
            continue
        hits = keyword_hits(row['value'], keywords)
        score = sum(keywords[term] for term in hits)
        choices.append((score, not row['key'].startswith('skills.'), row, wordings))
    # For tied keyword coverage a work example makes a more specific letter than a skill.
    choices.sort(key=lambda choice: (-choice[0], -choice[1], choice[2]['key']))
    used = set()
    covered_terms = set()
    for _, _, row, wordings in choices:
        terms = set(keyword_hits(row['value'], keywords))
        if wordings[0] in used or (used and not terms.difference(covered_terms)):
            continue
        rows = [item for item in truthfulness_lookup(store, scope, row['key']) or []
                if item['id'] == row['id']]
        result = ground_qualification(row['value'], rows)
        if result['grounded']:
            yield wordings, rows, result
            used.add(wordings[0])
            covered_terms.update(terms)
        if len(used) == 2:
            return


def _interest(index, text):
    return {'paragraph_index': index, 'kind': 'interest', 'text': text,
            'fact_ids': [], 'claims': [], 'grounded': True, 'flags': []}


def _qualification_clause(text, fact):
    """Keep all content inside the selected sentence's first-person or skill wrapper."""
    if not text.endswith('.') or len(text.split()) > 70:
        return None
    if fact['key'].startswith('skills.'):
        skill = re.fullmatch(r'My skills include (.+)\.|(.+) is one of my skills\.', text)
        return (skill[1] or skill[2]) if skill else None
    return first_person_action(text)


def build_cover_letter(store, scope, job, resume, *, propose=None, verify=None):
    keywords = extract_keywords(job)
    facts = profile_facts(store, scope)
    title = _label(job.get('title'), '')
    company = _label(job.get('company'), 'your organization')
    role = f'the “{title}” opening' if title else 'the advertised opening'
    employer = f'“{company}”' if company == job.get('company') else company
    opening = [f'I am applying for {role} at {employer}.',
               f'I am interested in {role} at {employer}.']
    topics = _topics(job, keywords, facts)
    closing = ([f'I would welcome a conversation about the team’s plans for {topics}.',
                f'I would like to hear more about {topics} on your team.'] if topics else
               ['I would welcome a conversation about the team’s priorities for this role.',
                'I would like to hear more about the team’s plans.'])
    sentences = [_interest(0, opening[0])]
    alternatives = [opening]
    evidence = {}
    flags = []
    if title != job.get('title') or company != job.get('company'):
        flags.append('Check the posting title and employer used in the opening sentence.')
    for wordings, rows, result in _qualification_choices(store, scope, resume, keywords, facts):
        evidence[len(sentences)] = rows
        sentences.append({'paragraph_index': 1, 'kind': 'qualification', 'text': wordings[0], **result})
        alternatives.append(wordings)
    if len(sentences) == 1:
        fallback = 'I would like to learn what the team hopes to accomplish with this hire.'
        sentences.append(_interest(1, fallback))
        alternatives.append([fallback])
        flags.append('No short candidate example could be grounded in the resume.')
    sentences.append(_interest(2, closing[0]))
    alternatives.append(closing)

    if propose:
        # Interest is a template choice. A qualification can be reworded, but
        # its observation and the identity of the person doing the work are fixed.
        raw = propose({'sentences': [{'kind': s['kind'], 'text': s['text'], 'alternatives': list(words)}
                                     for s, words in zip(sentences, alternatives)]})
        try:
            edits = CoverProposal.model_validate(raw).edits
            indices = {edit.sentence_index for edit in edits}
            if len(indices) != len(edits) or any(i >= len(sentences) for i in indices):
                raise ValueError('Unknown or duplicate sentence index.')
        except ValueError:
            edits = []
            flags.append('The proposed letter edits did not identify valid, unique sentences.')
        for edit in edits:
            i, text = edit.sentence_index, edit.text
            sentence = sentences[i]
            if text == sentence['text']:
                continue
            if i not in evidence:
                if text in alternatives[i]:
                    sentence['text'] = text
                    continue
                reasons = ['Interest sentences must use one of the posting-specific interest wordings.']
            else:
                rows = evidence[i]
                role = role_attribution_facts(
                    rows[0]['key'], lambda key: truthfulness_lookup(store, scope, key, facts=facts))
                clause = rows[0]['value'] if text in alternatives[i] else _qualification_clause(text, rows[0])
                if clause:
                    result = ground_qualification(clause, rows, role_facts=role)
                    result = verify_qualification(result, text, [*rows, *role], verify)
                    if result['grounded']:
                        sentence.update(text=text, **result)
                        continue
                    reasons = result['flags']
                else:
                    reasons = ['Use a short first-person sentence for this cited qualification.']
            for detail in reasons:
                reason = f'Kept sentence {i + 1}. {detail}'
                sentence['flags'].append(reason)
                flags.append(reason)
    paragraphs = [' '.join(s['text'] for s in sentences if s['paragraph_index'] == i) for i in range(3)]
    return {'text': '\n\n'.join(paragraphs), 'paragraphs': paragraphs, 'sentences': sentences, 'flags': flags}

"""One anonymous document per strict tool call. Weights and totals stay in Python."""
import re
from collections import defaultdict

from pydantic import Field, StrictInt

from ..claim_checker import HAIKU
from ..cover_letter import voice_context
from ..live_eval.finder import SCOPE, judge
from ..models import StrictModel
from ..profile_import import EMAIL, PHONE
from ..store import ident
from .catalog import digest, items_for
from .deterministic import measurements
from .posting import description_hash


class Decision(StrictModel):
    id: str
    points: StrictInt
    verdict: str = Field(min_length=1, max_length=450)
    evidence: str = Field(min_length=1, max_length=600)
    fact_ids: list[str]


class Decisions(StrictModel):
    items: list[Decision]


def without_contacts(text):
    # Keep complete, unchanged lines so returned quotes can be checked against the raw text.
    return '\n'.join(line for line in text.splitlines() if not EMAIL.search(line) and not PHONE.search(line))


def relevant_facts(facts, document, description):
    # Filter by the subjects of the document and posting. Preserve entire observations and role keys.
    def words(value):
        return set(re.findall(r'[\w+#]+', value.casefold())) - {
            'a', 'an', 'to', 'from', 'in', 'of', 'by', 'at', 'with', 'the', 'for', 'on', 'and', 'as', 'i', 'is'}
    subjects = words(document + ' ' + description)
    return [f for f in facts if words(str(f['value']) + ' ' + f['quote']) & subjects]


def term_in_quote(term, quote, document):
    # Match boundaries in the document: quoting just "SQL" from "NoSQL" cannot earn credit.
    spans = [m.span() for m in re.finditer(re.escape(quote), document)]
    pattern = r'(?<![\w+#])' + re.escape(term) + r'(?![\w+#])'
    return any(start <= m.start() and m.end() <= end
               for m in re.finditer(pattern, document, re.I) for start, end in spans)


def score(kind, text, original, items, decisions, facts, samples):
    observed = measurements(kind, text, original)
    by_id = defaultdict(list)
    for decision in decisions:
        by_id[decision['id']].append(decision)
    allowed = {f['id'] for f in facts}
    rows = []
    for item in items:
        key = item['id']
        if item['method'] == 'code':
            decision = observed[key]
        else:
            matches = by_id.pop(key, [])
            decision = dict(points=0, verdict='Missing or ambiguous decision', evidence='none', fact_ids=[])
            flags = []
            if len(matches) != 1:
                flags.append('missing_or_duplicate_id')
            else:
                decision.update(matches[0])
                evidence = decision['evidence']
                if decision['points'] not in item['scale']:
                    flags.append('invalid_points')
                if (evidence == 'none' and decision['points']) or (evidence != 'none' and
                        (not evidence.strip() or evidence not in text)):
                    flags.append('invalid_document_quote')
                    decision['reported_evidence'] = evidence
                    decision['evidence'] = 'none'
                if not allowed.issuperset(decision['fact_ids']) or (
                        decision['points'] and item['requires_facts'] and not decision['fact_ids']):
                    flags.append('invalid_fact_reference')
                if key.startswith('term.') and decision['points'] and not term_in_quote(
                        item['title'], evidence, text):
                    flags.append('term_missing_from_quote')
                if key == 'voice' and not samples:
                    flags.append('no_voice_samples')
            decision['flags'] = flags
            if flags:
                decision['points'] = 0
        rows.append({**decision, 'id': key, 'title': item['title'], 'method': item['method'],
                     'scale_max': max(item['scale']), 'weight': item['weight'],
                     'earned': decision['points'] * item['weight'], 'possible': max(item['scale']) * item['weight'],
                     **({'posting_quote': item['posting_quote']} if 'posting_quote' in item else {})})
    earned = sum(r['earned'] for r in rows)
    possible = sum(r['possible'] for r in rows)
    return dict(earned=earned, possible=possible, pct=round(100 * earned / possible, 2),
                items=rows, unexpected_ids=sorted(by_id))


def grade(store, kind, text, original, job, criteria, facts, samples):
    items = items_for(kind, criteria)
    if not text.strip() or not original.strip():
        raise ValueError('Grading requires a document and its original resume baseline')
    model_items = [{k: item[k] for k in ('id', 'title', 'levels', 'evidence', 'positive', 'negative', 'requires_facts',
                                         'posting_quote') if k in item} for item in items if item['method'] == 'model']
    document = without_contacts(text)
    facts = relevant_facts(facts, document, job['description'])
    context = dict(document=document, posting={k: job[k] for k in ('description', 'title', 'company') if k in job},
                   profile_facts=facts, items=model_items)
    if kind == 'resume':
        context['original_resume'] = without_contacts(original)
    else:
        context['voice_samples'] = voice_context(samples)
    rid = 'rubric-document-' + ident()
    store.event(SCOPE, rid, 'eval_unit', {'stage': 'quality', 'posting': job['identity']})
    decisions = judge(store, rid, Decisions, 'grade_document_rubric',
                      'Grade only document, once per supplied item ID. Levels are indexed from zero. Return the '
                      'unweighted integer level, a brief verdict, one exact contiguous quote from document '
                      '(or "none" for missing evidence), and supporting profile fact IDs. A positive level requires '
                      'a document quote. For requires_facts, positive levels also require supporting IDs. Only '
                      'profile_facts establish candidate qualifications. Verify each qualification, role boundary, '
                      'scope, negation and causal link. The original is a comparison, and voice samples are style '
                      'evidence only. No verified evidence for a criterion earns zero. For key terms cite the '
                      'literal term in its candidate context. Never treat an employer requirement as experience.',
                      context, min(8000, 450 + len(model_items) * 180), model=HAIKU, stage='rubric')
    return {**score(kind, text, original, items, [r.model_dump() for r in decisions.items], facts, samples),
            'kind': kind, 'version': f'{kind}.v1', 'rubric_hash': digest(items),
            'description_sha256': description_hash(job['description']), 'model': HAIKU, 'run_id': rid,
            'cost_usd': store.run_cost(SCOPE, rid)['estimated_usd']}

"""One anonymous document per strict tool call. Weights and totals stay in Python."""
import re
import unicodedata
from collections import defaultdict

from pydantic import Field, StrictInt, ValidationError

from ..claim_checker import HAIKU, response_issue
from ..cover_letter import voice_context
from ..live_eval import SCOPE
from ..live_eval.judgment import judge
from ..models import StrictModel
from ..profile_import import EMAIL, PHONE
from ..store import ident
from ..writing_structured import IncompleteStructuredResponse
from .catalog import VERSION, digest, items_for
from .deterministic import SHORT_LETTER_WORDS, literal, measurements
from .fit import active_facts
from .posting import description_hash


class Decision(StrictModel):
    id: str
    points: StrictInt
    verdict: str = Field(min_length=1, max_length=450)
    evidence: str = Field(min_length=1, max_length=600)
    fact_ids: list[str]


class Decisions(StrictModel):
    items: list[Decision]



_QUOTE_MAP = str.maketrans({'\u2018': "'", '\u2019': "'", '\u201c': '"', '\u201d': '"', '\u2013': '-', '\u2014': '-',
                            '\u2022': ' ', '\u25cf': ' ', '\u00b7': ' ', '\u2026': ' '})


def _norm(value):
    value = unicodedata.normalize('NFKC', value).translate(_QUOTE_MAP)
    return ' '.join(value.split()).casefold()


def quote_found(evidence, text):
    """True when the evidence quote, or every double-quoted segment inside it, occurs in the document.

    Normalizes Unicode punctuation, bullet glyphs, line wrapping and case. Graders often wrap a quote in
    quotation marks or join several short quotes with labels; each segment must still be verbatim.
    """
    if not evidence or not evidence.strip():
        return False
    body = _norm(text)
    quote = _norm(evidence).strip(' "\'')
    if quote and quote in body:
        return True
    # Graders join a heading or a wrapped date onto the next line with punctuation ("Skills: ...").
    # Accept when the quote's word tokens occur contiguously in the document's word tokens.
    words = lambda v: ' ' + ' '.join(re.findall(r'\w+', v)) + ' '
    if len(re.findall(r'\w+', quote)) >= 4 and words(quote) in words(body):
        return True
    segments = [_norm(m).strip() for m in re.findall(r'"([^"]{8,})"', unicodedata.normalize('NFKC', evidence).translate(_QUOTE_MAP))]
    return bool(segments) and all(seg in body for seg in segments)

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


def score(kind, text, original, items, decisions, facts, samples, *, job, prior_rows=None):
    observed = measurements(kind, text, original, items, facts)
    by_id = defaultdict(list)
    for decision in decisions:
        by_id[decision['id']].append(decision)
    allowed = {f['id'] for f in facts}
    rows = []
    for item in items:
        key = item['id']
        if item['method'] == 'code':
            decision = observed[key]
        elif prior_rows is not None:
            decision = prior_rows[key]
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
                        not quote_found(evidence, text)):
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
            if key == 'why':
                aliases = job.get('company_aliases') or []
                names = [job.get('company'), *(aliases if isinstance(aliases, list) else [])]
                if not any(isinstance(n, str) and n.strip() and literal(n).search(text) for n in names):
                    flags.append('posting_company_absent')
                    decision.update(points=0, evidence='none', verdict='No posting company name or supplied alias in the letter.')
            if key == 'examples' and decision['points'] > 1 and observed['length']['words'] < SHORT_LETTER_WORDS:
                flags.append('short_letter_examples_cap')
                decision.update(points=1, verdict=decision['verdict'] + ' Below 150 words, examples earn at most level 1.')
        rows.append({**decision, 'id': key, 'title': item['title'], 'method': item['method'],
                     'scale_max': max(item['scale']), 'weight': item['weight'],
                     'earned': decision['points'] * item['weight'], 'possible': max(item['scale']) * item['weight'],
                     **({'posting_quote': item['posting_quote']} if 'posting_quote' in item else {})})
    earned = sum(r['earned'] for r in rows)
    possible = sum(r['possible'] for r in rows)
    return dict(earned=earned, possible=possible, pct=round(100 * earned / possible, 2),
                items=rows, unexpected_ids=sorted(by_id))


def repair_citations(store, rid, instructions, context, model_items, levels, decisions, text, facts, *,
                     scope=SCOPE, stage='rubric', application_job_id=None):
    """One bounded repair turn for positive decisions whose quote is not in the graded document or whose
    fact IDs are unknown. Graders sometimes quote the original resume supplied for comparison."""
    allowed = {f['id'] for f in facts}
    bad = [d['id'] for d in decisions if d['points'] and (
        (d['evidence'] != 'none' and not quote_found(d['evidence'], text)) or not allowed.issuperset(d['fact_ids']))]
    if not bad:
        return decisions
    store.event(scope, rid, 'rubric_citation_repair', {'items': bad})
    retry = dict(context, items=[i for i in model_items if i['id'] in bad],
                 repair_instruction=('Your previous evidence for these IDs was not an exact quote from `document` (the '
                                     'version being graded; never quote original_resume) or cited unknown fact IDs. '
                                     'Re-score only these IDs: quote verbatim from `document`, cite only listed '
                                     'profile_facts IDs, or give 0 with evidence "none".'))
    try:
        reply = judge(store, rid, Decisions, 'grade_document_rubric', instructions, retry,
                      min(8000, 450 + len(bad) * 180), model=HAIKU, stage=stage, scope=scope,
                      application_job_id=application_job_id)
    except (ValidationError, IncompleteStructuredResponse):
        return decisions
    fixed = {r.id: r.model_dump() for r in reply.items if r.id in bad and r.points in levels[r.id]}
    return [fixed.get(d['id'], d) for d in decisions]


def same_text(text, original):
    return text.rstrip('\n') == original.rstrip('\n')


def grade(store, kind, text, original, job, criteria, facts, samples, *, scope=SCOPE, run_id=None,
          prior_grade=None, force_regrade=False):
    facts = active_facts(facts)
    items = items_for(kind, criteria, facts)
    if not text.strip() or not original.strip():
        raise ValueError('Grading requires a document and its original resume baseline')
    model_items = [{k: item[k] for k in ('id', 'title', 'scale', 'levels', 'evidence', 'positive', 'negative', 'requires_facts',
                                         'posting_quote') if k in item} for item in items if item['method'] == 'model']
    document = without_contacts(text.rstrip('\n'))
    # Same evidence set for every document graded against this candidate, so base and tailored versions
    # are judged symmetrically (a lexical filter on the document made citations valid for one and not the other).
    facts = [f for f in facts if not f.get('fit_only')]
    context = dict(document=document, posting={k: job[k] for k in ('description', 'title', 'company', 'company_aliases') if k in job},
                   profile_facts=facts, items=model_items)
    if kind == 'resume':
        context['original_resume'] = without_contacts(original.rstrip('\n'))
    else:
        context['voice_samples'] = voice_context(samples)
    rid = run_id or 'rubric-document-' + ident()
    stage = 'resume_gate' if run_id else 'rubric'
    application_job_id = job['identity'] if run_id else None
    before = store.run_cost(scope, rid)['estimated_usd'] if run_id else 0.
    store.event(scope, rid, 'eval_unit', {'stage': stage if run_id else 'quality', 'posting': job['identity']})
    instructions = (
        'Score each supplied ID independently at its unweighted integer level; points must be one of that item\'s scale values (levels[i] describes scale[i]). Give a short verdict and one '
        'exact contiguous document quote, or "none" for missing evidence. Positive levels require a quote, '
        'and for requires_facts also cite supporting profile fact IDs. Keep each verdict to one short sentence. '
        'For coverage and mapped stories, consider only the supplied backed-up posting items. Never penalize '
        'omitted logistics or unsupported requirements. For must.N use posting_quote as the criterion. Copy evidence ONLY from document, including for '
        'must.N, impact and scope. Copy a short exact span from one line without joining lines, inserting '
        'ellipses, or quoting the comparison resume, posting or fact instead. '
        'Search the whole document including Skills for supported direct or equivalent evidence. A named skill '
        'alone cannot establish a required activity or duration. For term.N quote the literal term in candidate '
        'context. For grounding only profile_facts establish candidate claims. Check every role, actor, scope, '
        'negation and causal link. Unsupported self-endorsements count. Employer details, a missing close and '
        'proposed actions are outside grounding. The original is a comparison and voice samples establish style. '
        'For why, addressing another employer earns zero even when both firms are mentioned. Distinguish past '
        'employers in work stories. Evaluate supported examples on their own merits.')
    levels = {i['id']: i['scale'] for i in items if i['method'] == 'model'}
    result = dict(kind=kind, version=f'{kind}.{VERSION}', rubric_hash=digest([VERSION, items]), model=HAIKU,
                  run_id=rid, description_sha256=description_hash(job['description']),
                  input_hash=digest([scope, job['identity'], VERSION, HAIKU, kind, items, context,
                                     text.rstrip('\n'), original.rstrip('\n')]))
    if (prior_grade and not force_regrade and same_text(text, original)
            and prior_grade.get('input_hash') == result['input_hash']):
        store.event(scope, rid, 'rubric_identical_skip', {'stage': stage, 'base_run_id': prior_grade['run_id']})
        if prior_grade['status'] == 'complete':
            prior_rows = {r['id']: r for r in prior_grade['items'] if r['method'] == 'model'}
            result.update(score(kind, text, original, items, [], facts, samples, job=job, prior_rows=prior_rows))
        else:
            result['reason'] = prior_grade['reason']
        return {**result, 'status': prior_grade['status'], 'reused': True, 'attempts': 0, 'cost_usd': 0.}
    for attempt in (1, 2):
        try:
            reply = judge(store, rid, Decisions, 'grade_document_rubric', instructions, context,
                          min(8000, 450 + len(model_items) * 180), model=HAIKU, stage=stage,
                          scope=scope, application_job_id=application_job_id)
            if (len(reply.items) != len(levels) or {r.id for r in reply.items} != levels.keys()
                    or any(r.points not in levels[r.id] for r in reply.items)):
                raise IncompleteStructuredResponse('Return each supplied ID once with an allowed level.')
        except (ValidationError, IncompleteStructuredResponse) as exc:
            reason = response_issue(exc)
            store.event(scope, rid, 'invalid_structured_response', dict(tool='grade_document_rubric', stage=stage,
                        attempt=attempt, error_type=type(exc).__name__, reason=reason))
            context['previous_response_error'] = reason
            context['retry_instruction'] = ('Return a complete native items array, exactly one row per supplied ID. '
                'Use allowed integer levels, verdicts of at most 450 characters, verbatim quotes of at most '
                '600 characters and arrays of fact IDs.')
            continue
        decisions = [r.model_dump() for r in reply.items]
        decisions = repair_citations(store, rid, instructions, context, model_items, levels, decisions, text, facts,
                                     scope=scope, stage=stage, application_job_id=application_job_id)
        result.update(score(kind, text, original, items, decisions,
                            facts, samples, job=job), status='complete')
        break
    else:
        result.update(status='incomplete', reason='Invalid structured grading response')
    return {**result, 'attempts': attempt, 'cost_usd': store.run_cost(scope, rid)['estimated_usd'] - before}

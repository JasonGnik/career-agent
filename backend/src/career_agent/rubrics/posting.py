"""Extract and cache quoted criteria independently of the candidate."""
from ..file_io import lock_exclusive
import hashlib
import json

from pydantic import Field

from ..claim_checker import HAIKU
from ..live_eval import SCOPE
from ..live_eval.judgment import judge
from .catalog import VERSION, RubricInputError
from ..file_io import write_json
from ..models import StrictModel
from ..store import ident


class Clause(StrictModel):
    name: str = Field(min_length=1, max_length=180)
    quote: str = Field(min_length=1, max_length=450)


class Criteria(StrictModel):
    must: list[Clause]
    nice: list[Clause]
    term: list[Clause]


def clean(description, criteria):
    """Drop extracted clauses that are duplicates, empty or not verbatim; never invent replacements."""
    seen, out = set(), {}
    for group, clauses in Criteria.model_validate(criteria).model_dump().items():
        out[group] = []
        for clause in clauses:
            name, quote = clause['name'], clause['quote']
            key = ('term' if group == 'term' else 'criterion', name.strip().casefold())
            if (not name.strip() or not quote.strip() or quote not in description or key in seen
                    or (group == 'term' and name not in quote)):
                continue
            seen.add(key)
            out[group].append(clause)
    if criteria['must'] and not out['must']:
        raise RubricInputError('No valid must-have criterion extracted. Inspect the extraction trace.')
    return out


def validate(description, criteria):
    seen = set()
    for group, clauses in Criteria.model_validate(criteria).model_dump().items():
        for clause in clauses:
            name, quote = clause['name'], clause['quote']
            key = ('term' if group == 'term' else 'criterion', name.strip().casefold())
            if (not name.strip() or not quote.strip() or quote not in description or key in seen
                    or (group == 'term' and name not in quote)):
                raise RubricInputError('Invalid or duplicate posting criterion. Inspect the extraction trace.')
            seen.add(key)
    return criteria


def description_hash(description):
    return hashlib.sha256(description.encode('utf-8')).hexdigest()


def cache_file(directory, description):
    return directory / f'posting.{VERSION}-{description_hash(description)}.json'


def posting_rubric(store, directory, description, identity, frozen=None, *, scope=SCOPE, run_id=None):
    if not description.strip():
        raise RubricInputError('Missing posting description')
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = cache_file(directory, description)
    with path.with_suffix('.lock').open('a', encoding='utf-8') as lock:
        lock_exclusive(lock)
        if path.exists():
            entry = json.loads(path.read_text(encoding='utf-8'))
            if entry['description_sha256'] != description_hash(description):
                raise RubricInputError('Cached posting description hash differs')
            cached = validate(description, entry['criteria'])
            if frozen is not None and frozen != cached:
                raise RubricInputError('Frozen posting criteria disagree with the shared cache. Use the original comparison cache.')
            return cached, 0.
        rid = run_id or f'rubric-posting-{ident()}'
        before = store.run_cost(scope, rid)['estimated_usd'] if run_id else 0.
        store.event(scope, rid, 'eval_unit', {'stage': 'resume_gate' if run_id else 'quality', 'posting': identity})
        if frozen is not None:
            criteria = validate(description, frozen)
            write_json(path, dict(description_sha256=description_hash(description), criteria=criteria,
                            model=HAIKU, run_id=rid, cost_usd=0., origin='prior rubric'))
            store.event(scope, rid, 'rubric_reused', {'description_sha256': description_hash(description)})
            return criteria, 0.
        criteria = judge(store, rid, Criteria, 'extract_posting_rubric',
                         'Extract distinct mandatory qualifications and explicit eligibility gates under must, '
                         'and preferred qualifications under nice. Keep OR alternatives together. Under term '
                         'list distinctive skill or methodology names verbatim. Give every item a short contiguous '
                         'verbatim posting quote. Keep importance order within each group. Use empty arrays when absent.',
                         {'description': description}, 4000, model=HAIKU, stage='resume_gate' if run_id else 'rubric',
                         scope=scope, application_job_id=identity if run_id else None).model_dump()
        dropped = sum(map(len, criteria.values()))
        criteria = clean(description, criteria)
        dropped -= sum(map(len, criteria.values()))
        if dropped:
            store.event(scope, rid, 'rubric_clauses_dropped', {'count': dropped})
        cost = store.run_cost(scope, rid)['estimated_usd'] - before
        write_json(path, dict(description_sha256=description_hash(description), criteria=criteria,
                        model=HAIKU, run_id=rid, cost_usd=cost))
        return criteria, cost

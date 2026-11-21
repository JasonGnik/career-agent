"""Pair documents by posting identity, fixed rubric and variant name."""
from .catalog import RubricInputError
from ..live_eval.materials import table
from ..live_eval.rubric_stage import score_text


def comparison(before, after):
    def index(results):
        indexed = {}
        for posting in results:
            for name, doc in posting['documents'].items():
                key = (posting['identity'], name)
                if key in indexed:
                    raise RubricInputError('Duplicate posting identity and variant')
                indexed[key] = {**doc, 'edition': posting['version']}
        return indexed
    left, right = index(before), index(after)
    rows, details = [], []
    for identity, name in sorted(left.keys() | right.keys()):
        a, b = left.get((identity, name)), right.get((identity, name))
        def display(doc):
            return f"{score_text(doc)} · {doc['edition']}" if doc else 'Missing'
        delta = 'Unpaired'
        if all(doc and 'items' in doc for doc in (a, b)):
            if (a['edition'], a['rubric_hash'], a['description_sha256']) != (b['edition'], b['rubric_hash'], b['description_sha256']):
                delta = 'Posting or rubric changed'
            elif a.get('basis_hash') != b.get('basis_hash'):
                delta = 'Original or grading context changed'
            else:
                delta = f"{b['earned'] - a['earned']:+d}"
                old = {r['id']: r for r in a['items']}
                for r in b['items']:
                    previous = old[r['id']]
                    if previous['earned'] != r['earned']:
                        details.append([identity, name, r['id'], previous['earned'], r['earned'],
                                        previous['evidence'], r['evidence']])
        rows.append([identity, name, display(a), display(b), delta,
                     f"{a['cost_usd']:.6f}" if a and 'cost_usd' in a else '—',
                     f"{b['cost_usd']:.6f}" if b and 'cost_usd' in b else '—'])
    return '\n\n'.join(['# Rubric comparison',
        table(['Posting','Document','Before','After','Δ points','Before grading USD','After grading USD'],rows),
        '## Changed items', table(['Posting','Document','Item','Before points','After points','Before quote','After quote'],details)])

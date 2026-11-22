"""Versioned rubric data in the JSON subset of YAML 1.2."""
import hashlib
import json
from functools import cache

from ..config import ROOT
from .fit import fit_for

DIRECTORY = ROOT / 'evals' / 'rubrics'
VERSION = 'v3'
RUBRIC = f'rubric.{VERSION}'


class RubricInputError(ValueError):
    """An operator-facing diagnostic containing no material or provider response."""


def digest(value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    return hashlib.sha256(encoded).hexdigest()


@cache
def definitions(kind):
    if kind not in ('resume', 'cover', 'posting'):
        raise ValueError('Unknown rubric kind')
    return json.loads((DIRECTORY / f'{kind}.{VERSION}.yaml').read_text(encoding='utf-8'))['items']


def items_for(kind, criteria, facts=()):
    return document_items(kind, fit_for(criteria, facts))


def document_items(kind, fit):
    items = definitions(kind).copy()
    for template in definitions('posting'):
        group = template['id']
        for clause in fit['criteria'][group]:
            if clause['kind'] == 'skill' and clause['evidence'] == 'present':
                items.append({**template, 'id': clause['id'], 'title': clause['name'],
                              'posting_quote': clause['quote']})
    return items

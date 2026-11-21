"""Agreement with independent per-item labels. Compare raw levels and weighted totals."""
from collections import Counter

from .catalog import RubricInputError, items_for
from .posting import validate


def cases_from(data):
    cases = []
    seen = set()
    for case in data['cases']:
        job = data['postings'][case['posting']]
        profile = data['profiles'][case['profile']]
        criteria = validate(job['description'], job['criteria'])
        if case['kind'] not in ('resume', 'cover'):
            raise RubricInputError('Calibration supports resume and cover documents')
        items = items_for(case['kind'], criteria)
        labels = case['expected']
        if set(labels) != {i['id'] for i in items} or case['id'] in seen:
            raise RubricInputError('Calibration requires unique cases and labels for every item')
        for item in items:
            level, reason = labels[item['id']]
            if type(level) is not int or level not in item['scale'] or not reason.strip():
                raise RubricInputError('Invalid calibration label or rationale')
        if not case['document'].strip() or not profile['original'].strip():
            raise RubricInputError('Calibration documents and originals must contain text')
        seen.add(case['id'])
        cases.append((case, dict(job, identity=case['posting']), profile))
    if not cases:
        raise RubricInputError('Empty calibration set')
    return cases


def agreement(results):
    binary = Counter()
    exact = within = total = absolute = model_exact = model_total = 0
    for case in results:
        expected_total = 0
        for row in case['grade']['items']:
            expected, _ = case['expected'][row['id']]
            actual = row['points']
            exact += actual == expected
            within += abs(actual - expected) <= 1
            total += 1
            if row['method'] == 'model':
                model_exact += actual == expected
                model_total += 1
            if row['scale_max'] == 1:
                binary[expected, actual] += 1
            expected_total += row['weight'] * expected
        absolute += abs(case['grade']['earned'] - expected_total)
    n = binary.total()
    chance = (sum(sum(binary[i, j] for j in (0, 1)) * sum(binary[j, i] for j in (0, 1))
                  for i in (0, 1)) / n**2) if n else 1
    kappa = ((binary[0, 0] + binary[1, 1]) / n - chance) / (1 - chance) if chance < 1 else None
    return dict(documents=len(results), items=total, exact_pct=100 * exact / total,
                within_one_pct=100 * within / total, binary_items=n, binary_kappa=kappa,
                document_mae_points=absolute / len(results),
                model_exact_pct=100 * model_exact / model_total if model_total else None)

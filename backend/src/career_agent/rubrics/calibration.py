"""Agreement with independent per-item labels. Compare raw levels and weighted totals."""
from collections import Counter

from .catalog import RUBRIC, RubricInputError, items_for
from .posting import validate


def cases_from(data):
    if data.get('version') != RUBRIC:
        raise RubricInputError(f'Check labels against the current rubric and set version to {RUBRIC}.')
    cases = []
    seen = set()
    for case in data['cases']:
        job = data['postings'][case['posting']]
        profile = data['profiles'][case['profile']]
        criteria = validate(job['description'], job['criteria'])
        if case['kind'] not in ('resume', 'cover'):
            raise RubricInputError('Calibration supports resume and cover documents')
        items = items_for(case['kind'], criteria, profile['facts'])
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
    completed = 0
    item_trials, item_errors = Counter(), Counter()
    for case in results:
        if case['grade'].get('status') == 'incomplete':
            continue
        completed += 1
        expected_total = 0
        for row in case['grade']['items']:
            expected, _ = case['expected'][row['id']]
            actual = row['points']
            item_trials[row['id']] += 1
            item_errors[row['id']] += actual != expected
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
    return dict(version=RUBRIC, documents=completed, incomplete_documents=len(results) - completed,
                items=total, exact_pct=100 * exact / total if total else None,
                within_one_pct=100 * within / total if total else None, binary_items=n, binary_kappa=kappa,
                document_mae_points=absolute / completed if completed else None,
                by_item={k: dict(graded=n, disagreements=item_errors[k]) for k, n in item_trials.items()},
                model_exact_pct=100 * model_exact / model_total if model_total else None)

"""Human yes/no labels for Finder evals. This path never queues or submits an application."""
from dataclasses import asdict
import csv
import json
import random
from pathlib import Path

from ..store import now
from .criteria import display_location
from .levels import posting_level
from .snapshot import build_snapshot

LABEL_KIND = 'eval_label'
BATCH_KIND = 'settings'
BATCH_ID = 'label_batch'
DEFAULT_SEED = 146
THRESHOLD = 60
DESCRIPTION_LIMIT = 1600
LABELS = frozenset({'yes', 'no'})
# Fields the model used to score the job. Never sent to the labeling deck.
HIDDEN = frozenset({
    'overall', 'scores', 'band', 'apply_ready', 'technical', 'experience', 'behavioral', 'career',
    'strengths', 'gaps', 'summary', 'criteria_checks', 'mismatch_flag', 'tier', 'score', 'reason',
    'assessment', 'feedback', 'brief', 'required_skills', 'preferred_skills',
})
EXPORT_FIELDS = ('id', 'company', 'title', 'location', 'pay', 'url', 'label', 'reason',
                 'finder_score', 'labeled_at')


def default_csv(root: Path) -> Path:
    return Path(root) / 'evals' / 'label-set.csv'


def default_export(root: Path) -> Path:
    return Path(root) / 'evals' / 'labels.csv'


def _row_id(job_id):
    return str(int(job_id))


def load_ids(path: Path):
    with path.open(encoding='utf-8', newline='') as handle:
        rows = list(csv.DictReader(handle))
    if not rows or 'id' not in rows[0]:
        raise ValueError('Label set CSV must include an id column')
    ids, prefilled = [], {}
    for row in rows:
        job_id = int(row['id'])
        ids.append(job_id)
        label = (row.get('label') or '').strip().casefold()
        if label in LABELS:
            prefilled[job_id] = {'label': label, 'reason': (row.get('reason') or '').strip()}
    return ids, prefilled


def load_batch(store, scope, path: Path, *, seed=DEFAULT_SEED, replace=False):
    """Shuffle once and remember the order. Existing labels are kept unless replace is set."""
    path = Path(path)
    ids, prefilled = load_ids(path)
    existing = store.get(scope, BATCH_KIND, BATCH_ID)
    if existing and not replace:
        job_ids = [int(i) for i in existing['job_ids']]
    else:
        job_ids = list(dict.fromkeys(ids))
        random.Random(seed).shuffle(job_ids)
        store.put(scope, BATCH_KIND, BATCH_ID, {
            'job_ids': job_ids, 'seed': seed, 'source': str(path), 'created_at': now(),
        })
    for job_id, item in prefilled.items():
        if job_id in job_ids and (replace or store.get(scope, LABEL_KIND, _row_id(job_id)) is None):
            record_label(store, scope, job_id, item['label'], item['reason'], source='label-set')
    return batch_view(store, scope)


def batch_record(store, scope):
    saved = store.get(scope, BATCH_KIND, BATCH_ID)
    if not saved:
        return None
    return saved


def record_label(store, scope, job_id, label, reason='', *, source='label-deck'):
    """Save a yes/no label. Does not change finder_jobs status or start an application."""
    label = (label or '').strip().casefold()
    if label not in LABELS:
        raise ValueError('Label must be yes or no')
    job_id = int(job_id)
    posting = _posting(store, scope, job_id)
    if posting is None:
        raise ValueError('Unknown Finder job')
    payload = {
        'job_id': job_id, 'label': label, 'reason': (reason or '').strip(),
        'source': source, 'labeled_at': now(),
        'finder_score': posting['overall'],
        'company': posting['company'], 'title': posting['title'],
    }
    store.put(scope, LABEL_KIND, _row_id(job_id), payload)
    export_labels(store, scope)
    return payload


def labels_for(store, scope):
    rows = store.all(scope, LABEL_KIND)
    return {int(row['job_id']): row for row in rows if row.get('job_id') is not None}


def _posting(store, scope, job_id):
    from .backlog import Backlog
    Backlog(store, scope)
    with store.db() as db:
        row = db.execute('SELECT * FROM finder_jobs WHERE scope=? AND id=?', (scope, job_id)).fetchone()
    if not row:
        return None
    posting = json.loads(row['posting'] or '{}')
    return {
        'id': row['id'], 'company': posting.get('company') or '', 'title': posting.get('title') or '',
        'location': display_location(posting.get('location') or ''),
        'location_source': posting.get('location') or '',
        'experience_years_min': posting.get('experience_years_min'),
        'salary': posting.get('salary'), 'url': posting.get('employer_url') or posting.get('apply_url') or posting.get('url') or '',
        'posted_at': posting.get('posted_at'), 'employment_type': posting.get('employment_type'),
        'remote_status': posting.get('remote_status') or 'unknown',
        'ats': posting.get('ats'), 'description': posting.get('description') or '',
        'overall': row['overall'], 'status': row['status'],
    }


def public_job(posting):
    """Job card for the labeling deck: employer facts only, no Finder score."""
    card = {k: v for k, v in posting.items() if k not in HIDDEN and k != 'overall'}
    snapshot_source = {**posting, 'location': posting.get('location_source') or posting.get('location')}
    card['posting_level'] = asdict(posting_level(posting))
    card['snapshot'] = build_snapshot(snapshot_source)
    card.pop('location_source', None)
    # The snapshot is built from the full posting; do not send a clipped wall of text.
    card['description'] = None
    return card


def batch_view(store, scope):
    saved = batch_record(store, scope)
    if not saved:
        return {'total': 0, 'labeled': 0, 'remaining': 0, 'jobs': [], 'done': True}
    known = labels_for(store, scope)
    jobs = []
    missing = 0
    for job_id in saved['job_ids']:
        if int(job_id) in known:
            continue
        posting = _posting(store, scope, job_id)
        if posting is None:
            missing += 1
            continue
        jobs.append(public_job(posting))
    labeled = sum(1 for job_id in saved['job_ids'] if int(job_id) in known)
    total = len(saved['job_ids'])
    return {'total': total, 'labeled': labeled, 'remaining': len(jobs), 'jobs': jobs,
            'done': len(jobs) == 0, 'missing': missing}


def export_labels(store, scope, path=None):
    path = Path(path or default_export(store.app_path.parent))
    path.parent.mkdir(parents=True, exist_ok=True)
    saved = batch_record(store, scope)
    order = [int(i) for i in saved['job_ids']] if saved else []
    known = labels_for(store, scope)
    # Keep the batch order, then any extra labels not in the batch.
    ids = list(dict.fromkeys([*order, *sorted(known)]))
    rows = []
    for job_id in ids:
        label = known.get(job_id)
        if not label:
            continue
        posting = _posting(store, scope, job_id) or {}
        rows.append({
            'id': job_id, 'company': posting.get('company') or label.get('company') or '',
            'title': posting.get('title') or label.get('title') or '',
            'location': posting.get('location') or '',
            'pay': posting.get('salary') or '', 'url': posting.get('url') or '',
            'label': label['label'], 'reason': label.get('reason') or '',
            'finder_score': posting.get('overall') if posting else label.get('finder_score'),
            'labeled_at': label.get('labeled_at') or '',
        })
    with path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=EXPORT_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return path, rows


def evaluate(rows, *, threshold=THRESHOLD):
    """Compare Finder's >= threshold call to the human yes label."""
    labeled = [row for row in rows if row.get('label') in LABELS]
    predicted = [row for row in labeled if _score(row) >= threshold]
    actual = [row for row in labeled if row['label'] == 'yes']
    true_pos = [row for row in predicted if row['label'] == 'yes']
    false_pos = [row for row in predicted if row['label'] == 'no']
    false_neg = [row for row in actual if _score(row) < threshold]
    precision = len(true_pos) / len(predicted) if predicted else None
    recall = len(true_pos) / len(actual) if actual else None
    return {
        'labeled': len(labeled),
        'yes': len(actual),
        'no': sum(1 for row in labeled if row['label'] == 'no'),
        'threshold': threshold,
        'precision': precision,
        'recall': recall,
        'true_positive': len(true_pos),
        'false_positive': len(false_pos),
        'false_negative': len(false_neg),
        'disagreements': [
            {**_disagreement(row), 'kind': 'finder_yes_human_no'} for row in false_pos
        ] + [
            {**_disagreement(row), 'kind': 'finder_no_human_yes'} for row in false_neg
        ],
    }


def _score(row):
    value = row.get('finder_score')
    if value is None:
        value = row.get('overall')
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _disagreement(row):
    return {
        'id': row.get('id') or row.get('job_id'),
        'company': row.get('company') or '',
        'title': row.get('title') or '',
        'finder_score': row.get('finder_score', row.get('overall')),
        'label': row['label'],
    }


def report(result):
    lines = [
        f"{result['labeled']} labeled ({result['yes']} yes, {result['no']} no) · "
        f"Finder threshold {result['threshold']}",
    ]
    prec = '—' if result['precision'] is None else (
        f"{result['precision'] * 100:.1f}% ({result['true_positive']}/{result['true_positive'] + result['false_positive']})")
    rec = '—' if result['recall'] is None else (
        f"{result['recall'] * 100:.1f}% ({result['true_positive']}/{result['true_positive'] + result['false_negative']})")
    lines.append(f'Precision of Finder >= {result["threshold"]} vs your yes: {prec}')
    lines.append(f'Recall of your yes at Finder >= {result["threshold"]}: {rec}')
    if result['disagreements']:
        lines.append('Disagreements')
        lines.append('id  company  title  finder  you  kind')
        for row in result['disagreements']:
            lines.append(f"{row['id']}  {row['company']}  {row['title']}  {row['finder_score']}  {row['label']}  {row['kind']}")
    else:
        lines.append('No disagreements.')
    return '\n'.join(lines)

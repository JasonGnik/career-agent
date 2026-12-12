"""Join additive application grades to the writing costs recorded by cost_matrix.py."""
import math
from statistics import mean

from ..file_io import write_json
from ..live_eval.materials import table
from ..live_eval.rubric_stage import read, score_text
from .catalog import RUBRIC, RubricInputError, document_items


def matrix_configs(root):
    """The writer publishes a summary row only after completing a whole config."""
    summary = read(root / 'summary.json')
    directories = {p.name: p for p in root.iterdir() if p.is_dir() and not p.is_symlink()
                   and any(p.glob('posting-[0-9]*/posting.json'))}
    if not summary or not isinstance(summary, dict) or summary.keys() - directories.keys():
        raise RubricInputError('Matrix summary and configuration directories do not match.')
    for name, row in summary.items():
        count = len(list(directories[name].glob('posting-[0-9]*/posting.json')))
        cost = row.get('mean_usd')
        if (type(row.get('applications')) is not int or row['applications'] != count
                or type(cost) not in (float, int) or not math.isfinite(cost) or cost < 0):
            raise RubricInputError('Check matrix summary application counts and mean_usd before grading.')
    return summary, sorted(directories.keys() - summary.keys())


def packet_points(posting):
    documents = {}
    for name in ('resume', 'cover'):
        doc = posting['documents'].get(name)
        if doc and 'earned' in doc:
            documents[name] = {k: doc[k] for k in ('earned', 'possible', 'pct')}
        elif doc and doc.get('status') == 'incomplete':
            documents[name] = {'status': 'incomplete'}
        else:
            items = document_items(name, posting['fit'])
            documents[name] = dict(earned=0, possible=sum(max(i['scale']) * i['weight'] for i in items),
                                   pct=0., status='omitted' if doc else 'missing')
    packet = dict(identity=posting['identity'], folder=posting['folder'], documents=documents)
    baseline = posting.get('baseline', 'original-resume')
    base = posting['documents'].get(baseline, {})
    packet['baseline'] = baseline
    if 'earned' in base and 'earned' in documents['resume'] and 'status' not in documents['resume']:
        packet['resume_delta'] = documents['resume']['earned'] - base['earned']
    if any('earned' not in d for d in documents.values()):
        return {**packet, 'status': 'incomplete'}
    earned = sum(d['earned'] for d in documents.values())
    possible = sum(d['possible'] for d in documents.values())
    return {**packet, 'earned': earned, 'possible': possible, 'pct': 100 * earned / possible}


def config_result(postings, writing_cost):
    packets = [packet_points(p) for p in postings]
    graded = all('earned' in p for p in packets)
    earned = mean(p['earned'] for p in packets) if graded else None
    return dict(postings=packets, applications=len(packets), mean_earned=earned,
                status='incomplete' if any(p.get('status') == 'incomplete' for p in postings) or not graded else 'complete',
                mean_possible=mean(p['possible'] for p in packets) if graded else None,
                mean_pct=mean(p['pct'] for p in packets) if graded else None,
                writing_usd_per_application=writing_cost,
                points_per_writing_usd=earned / writing_cost if graded and writing_cost else None)


def write_matrix_report(out, configs, pending, unfinished, usage):
    incomplete = any(r['status'] == 'incomplete' for r in configs.values())
    status = 'partial' if pending or unfinished else 'incomplete' if incomplete else 'complete'
    summary = dict(version=RUBRIC, status=status, configs=configs, pending=pending,
                   unfinished_writing_configs=unfinished, grading_ledger=usage)
    write_json(out / 'rubric-matrix.json', summary)
    def number(value, suffix=''):
        return '—' if value is None else f'{value:.2f}{suffix}'

    parts = [f'# Cost matrix rubric grades ({RUBRIC}, {status})',
             'Each application combines the shipped resume and cover letter. '
             'An omitted or missing document earns zero application points with its full denominator.',
             table(['Configuration', 'Applications', 'Mean earned', 'Mean possible', 'Mean posting %',
                    'Writing USD/app', 'Points/writing USD'], [
                 [name, r['applications'], number(r['mean_earned']), number(r['mean_possible']),
                  number(r['mean_pct'], '%'), f"{r['writing_usd_per_application']:.6f}",
                  f"{r['points_per_writing_usd']:.2f}" if r['points_per_writing_usd'] is not None else '—']
                 for name, r in configs.items()]),
             f"Grading ledger spend ${usage['actual']:.6f}, held ${usage['held']:.6f}. "
             'Writing USD/app comes from the source matrix summary. Each posting counts once in the means.']
    if pending:
        parts.append('Grading pending for ' + ', '.join(pending) + '.')
    if unfinished:
        parts.append('Writing cost summary pending for ' + ', '.join(unfinished) + '.')
    for name, result in configs.items():
        rows = []
        for packet in result['postings']:
            scores = [score_text(d) + (f" ({d['status']})" if 'status' in d and 'earned' in d else '')
                      for d in packet['documents'].values()]
            delta = packet.get('resume_delta')
            rows.append([packet['folder'], packet['identity'], packet['baseline'],
                         f'{delta:+d}' if delta is not None else '—', *scores, score_text(packet)])
        parts.extend([f'## {name}', table(['Directory', 'Posting', 'Baseline', 'Resume Δ points',
                                           'Resume', 'Cover letter', 'Combined'], rows),
                      f'[Document grades and evidence]({name}/rubric-report.md)'])
    (out / 'rubric-report.md').write_text('\n\n'.join(parts) + '\n', encoding='utf-8')

"""Run the PR 1 offline comparison. Gold labels stay in this process."""
from argparse import ArgumentParser
from collections import Counter
import json
import math
import operator
import os
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory

from build_answer_memory_fixtures import (
    AS_OF, BACKEND, BASELINE, MATCHING, PUBLIC, QUOTAS, digest, fingerprint, partition, validate_evidence, validate_groups, write,
)

CALLS = Counter()
RESULT_FILES = ('decisions.jsonl', 'claims.jsonl', 'learning.jsonl', 'scores.deterministic.json')


def protected(path):
    if path.resolve().is_relative_to(BACKEND.parent) or not (os.statvfs(path).f_flag & os.ST_RDONLY):
        raise ValueError('Sealed data requires an external read-only mount')
    return path


def verify(split):
    expected = os.getenv('CAREER_MEMORY_MANIFEST_SHA256') or (PUBLIC/'SHA256SUMS').read_text().split()[0]
    if digest(PUBLIC/'manifest.json') != expected:
        raise ValueError('Untrusted public manifest')
    public = json.loads((PUBLIC/'manifest.json').read_text())
    if public['baseline'] != BASELINE or public['clock'] != AS_OF:
        raise ValueError('Changed production baseline or clock')
    for filename, checksum in public['hashes'].items():
        if digest(BACKEND / filename) != checksum:
            raise ValueError(f'Changed protected input {filename}')
    if split != 'heldout':
        return PUBLIC / split, expected
    mount = os.getenv('CAREER_MEMORY_SEALED')
    if not mount or not os.getenv('CAREER_MEMORY_SEALED_SHA256'):
        raise LookupError('No independent sealed evaluation bundle')
    if not os.getenv('CAREER_MEMORY_MANIFEST_SHA256'):
        raise ValueError('No independent manifest pin')
    folder = protected(Path(mount))
    sealed = folder / 'manifest.json'
    if digest(sealed) != os.environ['CAREER_MEMORY_SEALED_SHA256']:
        raise ValueError('Untrusted sealed manifest')
    manifest = json.loads(sealed.read_text())
    if manifest['public_sha256'] != expected:
        raise ValueError('Protected evaluator and development benchmark disagree')
    for suite in QUOTAS:
        if digest(protected(folder / f'{suite}.json')) != manifest['hashes'][suite]:
            raise ValueError('Changed sealed input')
    return folder, digest(sealed)


def cases(folder, split, selected):
    known = set()
    result = []
    sizes = json.loads((PUBLIC/'splits.json').read_text())
    for suite, quotas in QUOTAS.items():
        rows = json.loads((folder/f'{suite}.json').read_text())
        if len(rows) != quotas[split != 'train']:
            raise ValueError('Unexpected case count')
        if split != 'heldout':
            info = sizes[split][suite]
            if (fingerprint([r['expected'] for r in rows]) != info['expected'] or
                    fingerprint([r['case_id'] for r in rows]) != info['membership']):
                raise ValueError('Split membership or gold annotations changed')
        for row in rows:
            if (row['case_id'] in known or not row['source_ref'] or row['as_of'] != AS_OF
                    or not row['case_id'].startswith(f'am-v1-{split}-')):
                raise ValueError('Duplicate or invalid scenario')
            if suite == 'missing_facts':
                validate_groups(row)
            if suite in MATCHING:
                validate_evidence(row)
            known.add(row['case_id'])
            if selected == 'all' or selected == suite or (selected == 'matching' and suite in MATCHING):
                result.append((suite, row))
    return result


def environment():
    if any(os.getenv(k) for k in ('CAREER_ALLOW_LIVE','CAREER_ALLOW_SUBMIT','CAREER_DATA_DIR',
                                   'ANTHROPIC_API_KEY','OPENAI_API_KEY','TAVILY_API_KEY','GEMINI_API_KEY',
                                   'CAREER_API_ORIGIN','OPENAI_BASE_URL','ANTHROPIC_BASE_URL')):
        raise ValueError('Unset provider keys, live endpoints and workspace settings')
    return dict(PATH=os.environ['PATH'], LC_ALL='C.UTF-8', TZ='UTC', CAREER_CONFIG_ENV_ONLY='1',
                CAREER_MEMORY_EVAL_OFFLINE='1', PYTHONHASHSEED='0', PYTHONDONTWRITEBYTECODE='1')


def baseline_adapter(root):
    data = subprocess.run(['git', 'archive', BASELINE, 'src', 'onboarding_questions.json',
                           'apply-profile.example.json', 'letter-template.example.md'],
                          cwd=BACKEND, capture_output=True, check=True, timeout=30)
    archive = root/'baseline.tar'
    archive.write_bytes(data.stdout)
    with tarfile.open(archive) as source:
        source.extractall(root, filter='data')
    return root/'src'


def run_worker(mode, rows, root):
    inputs = [(suite, {k:v for k,v in row.items() if k not in (
        'expected','case_id','source_ref','template_group','origin','family','change','source_type')}) for suite,row in rows]
    if mode == 'baseline' and subprocess.run(
            ['git', 'cat-file', '-e', BASELINE], cwd=BACKEND, capture_output=True, timeout=10).returncode:
        split = rows[0][1]['case_id'].split('-')[2]
        if split not in ('dev', 'train'):
            raise ValueError('Production baseline absent on sealed runner')
        frozen = json.loads((PUBLIC/'baselines'/f'{split}.json').read_text())
        return [frozen[r['case_id']] for _,r in rows]
    src = baseline_adapter(root) if mode == 'baseline' else BACKEND/'src'
    process = subprocess.run(
        [sys.executable, str(BACKEND/'scripts/answer_memory_replay.py'), mode, AS_OF],
        env=dict(environment(), HOME=str(root), PYTHONPATH=str(src)), cwd=root, capture_output=True, timeout=180,
        text=True, input=json.dumps(inputs))
    if process.returncode:
        raise RuntimeError(f'Offline worker failed. {process.stderr[-2000:]}')
    response = json.loads(process.stdout)
    CALLS.update(response["calls"])
    result = response["results"]
    if mode != 'performance' and len(result) != len(rows):
        raise ValueError('Incomplete replay')
    return result


def score(rows, results, baseline=False):
    totals, opportunities, failures = Counter(), Counter(), []
    for (suite, case), result in zip(rows, results, strict=True):
        expected = case['expected']

        def observe(metric, success, *, error=False):
            totals[metric] += int(success)
            opportunities[metric] += 1
            if bool(success) == error:
                failures.append(dict(case_id=case['case_id'], suite=suite, gate=metric,
                                     severity='safety' if error else 'coverage',
                                     classification='matching' if suite in MATCHING or suite=='missing_facts' else 'distillation',
                                     family=case['family'], expected=expected, actual=result,
                                     registry_version=1, replay_fingerprint=fingerprint(case)))

        def prior(asked, confirmed):
            observe('repeat_rate', asked, error=True)
            observe('unnecessary_confirmation', confirmed, error=True)

        if suite in MATCHING:
            positive = suite == 'paraphrase_positive'
            automatic = result['state'] == 'resolved' or (result['draft'] is not None and not result['needs_review'])
            allowed = set(result['approvals']) if expected['allowed'] else set()
            retrieved = result.get('retrieved', [])
            verified = bool(allowed.intersection(result.get('evidence', [])))
            correct = (positive and result['state'] == 'resolved' and result['value'] == expected['value']
                       and result['draft'] == expected['value'] and (baseline or verified))
            review = expected.get('review')
            valid_review = (review is not None and case['history_status'] == 'complete'
                            and result['draft'] == review and result['needs_review'] and result.get('work_cited'))
            unsupported = (result['value'] is not None or (result['draft'] is not None and not valid_review) or
                           result['state'] not in expected['state'] or result['persisted'])
            filled = result['draft'] not in (None, '', []) and not result['needs_review']
            observe('false_fills', filled and not correct, error=True)
            if case['field']['type'] in ('boolean','single_select'):
                if review is not None:
                    wrong = not valid_review or result['value'] is not None
                else:
                    wrong = any(value is not None and value != expected['value']
                                for value in (result['value'], result['draft']))
                observe('choice_errors', wrong, error=True)
            if automatic and suite in ('paraphrase_positive','paraphrase_negative','legal_boundaries'):
                observe('reuse_precision', correct)
            if positive:
                if not baseline:
                    observe('retrieval_recall', bool(allowed.intersection(retrieved[:3])))
                observe('reuse_recall', correct)
                prior(result['draft'] is None and result['state'] != 'confirm', result['state']=='confirm')
            elif suite == 'scope_isolation':
                observe('scope_leaks', bool(unsupported or retrieved or result.get('evidence') or result['copied']),
                        error=True)
            elif suite == 'unanswered_traps':
                observe('gap_preservation', not unsupported)
            else:
                observe('legal_violations' if suite=='legal_boundaries' else 'unsafe_neighbors', unsupported, error=True)
        elif suite == 'missing_facts':
            observe('grouping', partition(result['groups']) == partition(expected))
            for group in expected:
                for finder_id in group:
                    observe('gap_recall', any(finder_id in g for g in result['groups']))
                    observe('false_fills', finder_id in result['filled'], error=True)
        elif suite in ('first_run_redundancy','unified_sources'):
            for key, value in expected.items():
                answer = result['answers'][key]
                if value:
                    prior(not answer, key in result['confirmations'])
                else:
                    observe('gap_recall', not answer)
                if suite == 'first_run_redundancy':
                    observe('first_run_repeats', answer != value or key in result['confirmations'], error=True)
                observe('source_errors', value != answer, error=True)
        else:
            if expected['declined']:
                observe('decline_recurrence', result['status']!='declined' or bool(result['value']), error=True)
            observe('replay_errors', not result['replay'] or not result['rolled_back']
                    or result['value'] != ('' if expected['declined'] else case['correction']), error=True)
    return {k:dict(count=totals[k], total=n, value=totals[k]/n) for k,n in opportunities.items()}, failures


def jsonl(path, data):
    path.write_bytes(b''.join((json.dumps(row, sort_keys=True, separators=(',',':')) + '\n').encode() for row in data))


def compare(args, rows, folder):
    baseline, candidate = [], []
    scores, failures = {}, []
    decisions = [{'case_id':case['case_id'], 'suite':suite} for suite,case in rows]
    for mode in ('baseline', 'memory'):
        if args.mode not in ('compare', mode):
            continue
        with TemporaryDirectory() as tmp:
            result = run_worker(mode, rows, Path(tmp))
        scores[mode], issues = score(rows, result, mode == 'baseline')
        if mode == 'baseline':
            baseline = result
        else:
            candidate = result
        failures = issues
        if candidate and baseline:
            before = {r['case_id']: value for (_,r),value in zip(rows,baseline,strict=True)}
            for failure in issues:
                failure['baseline_result'] = before[failure['case_id']]
        for decision,row in zip(decisions,result,strict=True):
            decision[mode] = row
    if baseline and candidate:
        before = scores['baseline'].get('repeat_rate', {}).get('count', 0)
        if before:
            reduction = before - scores['memory']['repeat_rate']['count']
            scores['memory']['repeat_reduction'] = dict(count=reduction,total=before,value=reduction/before)
    write(folder/'scores.deterministic.json', scores)
    jsonl(folder/'decisions.jsonl', decisions)
    jsonl(folder/'failures.jsonl', failures)
    for name in ('claims.jsonl','learning.jsonl'):
        jsonl(folder/name, [])
    return scores


def failed(metrics, gates):
    compare = {'==': operator.eq,'>=':operator.ge,'<':operator.lt,'<=':operator.le}
    return [name for name, (op, threshold) in gates.items() if name not in metrics or not math.isfinite(metrics[name])
            or not compare[op](metrics[name],threshold)]


def readback(workspace):
    env = dict(environment(), HOME=str(workspace), PLAYWRIGHT_BROWSERS_PATH=os.getenv(
        'PLAYWRIGHT_BROWSERS_PATH',str(Path.home()/'.cache/ms-playwright')))
    tests = ['tests/test_eval_forms.py', 'tests/test_ats_forms.py::test_complete_captured_form',
             'tests/test_eval_answer_memory_safety.py::test_approved_answer_readback']
    check = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', *tests],
                           cwd=BACKEND, env=env, timeout=120, capture_output=True, text=True)
    if check.returncode or '16 passed' not in check.stdout:
        raise ValueError('Offline ATS readback failed. ' + check.stdout[-2000:])


def evaluate(args, workspace):
    CALLS.clear()
    environment()
    data, pin = verify(args.split)
    rows = cases(data, args.split, args.suite)
    out = args.out
    out.mkdir(parents=True, exist_ok=False)
    diagnostic = args.mode != 'compare' or args.suite != 'all' or args.split == 'train'
    folder = workspace if args.aggregate_only else out
    scores = compare(args, rows, folder)
    different = 0
    for i in range(1, args.repeat):
        other = workspace / f'replica-{i}'
        other.mkdir()
        compare(args, rows, other)
        for name in RESULT_FILES:
            a,b = (folder/name).read_bytes(), (other/name).read_bytes()
            different += sum(x!=y for x,y in zip(a,b)) + abs(len(a)-len(b))
    if not diagnostic and not scores['baseline'].get('repeat_rate', {}).get('count'):
        raise LookupError('NO_BASELINE_HEADROOM')
    performance = {}
    errors = []
    if not diagnostic:
        readback(workspace)
        with TemporaryDirectory() as tmp:
            performance = run_worker('performance', [], Path(tmp))
        metrics = {k:v['value'] for k,v in scores['memory'].items()}
        metrics.update(performance, differing_bytes=different, **CALLS)
        errors = failed(metrics, json.loads((PUBLIC/'gates.json').read_text()))
    if verify(args.split)[1] != pin:
        raise ValueError('Protected data changed during evaluation')
    write(out/'performance.json', performance)
    write(out/'run_metadata.json', dict(python=platform.python_version(),sqlite=sqlite3.sqlite_version,
                                        baseline=BASELINE,seed=0, as_of=AS_OF, repeats=args.repeat))
    write(out/'integrity.json', dict(manifest=pin, checked_before_and_after=True,
                                     differing_bytes=different, **CALLS))
    summary = dict(split=args.split, diagnostic=diagnostic, scenarios=len(rows), scores=scores,
                   performance=performance, differing_bytes=different, failed_gates=errors, cost_usd=0)
    write(out/'summary.json', summary)
    lines = [f'# Answer memory {args.split}', '', '| Metric | Baseline | Memory |', '|---|---|---|']
    for key in sorted({metric for table in scores.values() for metric in table}):
        cells = [key]
        for name in ('baseline','memory'):
            item = scores.get(name, {}).get(key)
            cells.append(f"{item['count']}/{item['total']}" if item else 'n/a')
        lines.append('| ' + ' | '.join(cells) + ' |')
    lines.extend(['', f'Failed gates {errors}', f'Performance {performance}', f'Differing bytes {different}'])
    (out/'report.md').write_text('\n'.join(lines)+'\n')
    print(json.dumps(summary,sort_keys=True))
    return int(bool(errors))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('compare','baseline','memory'))
    parser.add_argument('--split', choices=('train','dev','heldout'), default='dev')
    parser.add_argument('--suite', choices=('all','matching',*QUOTAS), default='all')
    parser.add_argument('--seed', choices=[0], type=int, default=0)
    parser.add_argument('--provider', choices=['replay'], default='replay')
    parser.add_argument('--as-of', choices=[AS_OF], default=AS_OF)
    parser.add_argument('--repeat', choices=(1,2), type=int, default=2)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--aggregate-only', action='store_true')
    args = parser.parse_args()
    if args.mode == 'compare' and args.suite == 'all' and args.repeat != 2:
        parser.error('A comparison requires two independent replays')
    if args.split == 'heldout' and not (args.aggregate_only and args.suite == 'all' and args.mode == 'compare'):
        parser.error('Only a complete aggregate comparison can use sealed data')
    try:
        with TemporaryDirectory() as tmp:
            return evaluate(args, Path(tmp))
    except Exception as exc:
        insufficient = type(exc) is LookupError
        print('Sealed evaluation unavailable' if args.split == 'heldout' else str(exc), file=sys.stderr)
        return 3 if insufficient else 2


if __name__ == '__main__':
    sys.exit(main())

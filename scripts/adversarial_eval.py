"""Replay private dictated transcripts through the intake API before loading any answer keys."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient


def replay(lines):
    with TemporaryDirectory() as tmp, patch.dict(os.environ, CAREER_DATA_DIR=tmp,
                                                  CAREER_CONFIG_ENV_ONLY='1', CAREER_ISOLATED_PROFILE='1'):
        from career_agent.api import create_app

        with TestClient(create_app(tmp)) as client:
            state = client.get('/profile/intake').raise_for_status().json()
            prompts = []
            for text in lines:
                pending = [*state['issues'], *state['missing']]
                focus = pending[0] if pending else None
                if focus:
                    prompts.append(focus)
                body = {'text': text, 'focus': focus}
                state = client.post('/profile/intake', json=body).raise_for_status().json()
            saved = client.get('/profile/intake').raise_for_status().json()
            if saved['values'] != state['values']:
                raise ValueError('Intake changed on reload')
    return {
        'values': {key: saved['values'][key] for key in saved['edited']},
        'issues': list(saved['issues']), 'prompts': prompts, 'turns': len(lines),
        'ready': not saved['missing'] and not saved['issues'],
    }


def normalized(key, value):
    if key == 'phone':
        return re.sub(r'\D', '', value)
    if key == 'locations.tiers':
        return [sorted(tier) for tier in value]
    if key in {'families.wanted', 'families.excluded', 'work_modes', 'employment_types', 'levels.keep'}:
        return sorted(value)
    if isinstance(value, str):
        return value.casefold().strip()
    return value


def score(result, key):
    values, expected = result['values'], key['expected']
    missing = expected.keys() - values.keys()
    wrong = {k for k in expected.keys() & values.keys()
             if normalized(k, values[k]) != normalized(k, expected[k])}
    extra = values.keys() - expected.keys() - {'summary', 'experience_summary', 'display_name'}
    correct = expected.keys() - missing - wrong
    resolved = correct.intersection(key['corrections']) - set(result['issues'])
    prompts = result['prompts']
    counts = dict(fields=len(expected), correct=len(correct), wrong=len(wrong), missing=len(missing),
                  extra=len(extra), turns=result['turns'], repeated=len(prompts) - len(set(prompts)),
                  resolved=len(resolved), corrections=len(key['corrections']), ready=int(result['ready']))
    counts['net'] = counts['correct'] - counts['wrong'] - counts['extra']
    return dict(counts=counts, missing=sorted(missing), wrong=sorted(wrong), extra=sorted(extra), **result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--report', type=Path, help='Private JSON with proposed answers')
    args = parser.parse_args()
    paths = sorted((args.directory / 'transcripts').glob('*.txt'))
    if not paths:
        parser.error('Supply transcripts/*.txt and matching keys/*.json')
    digest = hashlib.sha256()
    runs = {}
    for path in paths:
        text = path.read_bytes()
        digest.update(text)
        lines = [line for line in text.decode().splitlines() if line.strip()]
        if not lines:
            parser.error('Empty transcript')
        runs[path.stem] = replay(lines)

    total = Counter()
    reports = []
    for index, (name, result) in enumerate(runs.items(), 1):
        data = (args.directory / 'keys' / (name + '.json')).read_bytes()
        digest.update(data)
        row = score(result, json.loads(data))
        reports.append(row)
        total.update(row['counts'])
        print(index, row['counts'])
    print('Total', dict(total), digest.hexdigest())
    if args.report:
        args.report.write_text(json.dumps(dict(sha256=digest.hexdigest(), total=total, runs=reports), indent=2) + '\n')


if __name__ == '__main__':
    main()

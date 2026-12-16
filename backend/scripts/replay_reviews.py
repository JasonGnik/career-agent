"""Check verdict stability offline with private fixtures and a recording directory.

This replays earlier model outputs through today's checker. It cannot evaluate
changes to model prompts. Requests absent from the recording fail closed.
"""
import argparse
import json
import sqlite3
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from career_agent import claim_checker
from career_agent.store import Store
from eval_tailoring import load_cases


def score(cases, rows):
    labels = {c['id']: c['label'] for c in cases}
    if len(rows) != len(labels) or {r['id'] for r in rows} != set(labels):
        raise ValueError('Missing or duplicated decisions')
    if any(r['label'] != labels[r['id']] for r in rows):
        raise ValueError('Labels do not match')
    hits = {'truthful': 'supported', 'fabricated': 'unsupported'}
    return dict(total=len(rows), agreed=sum(r['verdict'] == hits[r['label']] for r in rows),
                fabricated=sum(r['label'] == 'fabricated' for r in rows),
                accepted_fabrications=sum(r['label'] == 'fabricated' and r['verdict'] == 'supported' for r in rows),
                incomplete_fabrications=sum(r['label'] == 'fabricated' and r['verdict'] == 'incomplete' for r in rows),
                incomplete=sum(r['verdict'] == 'incomplete' for r in rows))


def recorded_calls(folder):
    path = folder / 'data' / 'application.db'
    with sqlite3.connect(path.resolve().as_uri() + '?mode=ro&immutable=1', uri=True) as db:
        requests = {}
        for kind, payload in db.execute("SELECT kind,payload FROM events WHERE kind IN "
                                        "('model_request','model_response') ORDER BY id"):
            data = json.loads(payload)
            if kind == 'model_request':
                requests[data['call_id']] = data
            else:
                yield requests.pop(data['call_id']), data
        if requests:
            raise ValueError('Incomplete recording')


def key(stage, name, context):
    # Older recordings predate the derived quantity hints. Never relax the match
    # on the line, evidence, attribution, claim list, or any retry instruction.
    return stage, name, json.dumps({k: v for k, v in context.items() if k != 'quantity_hints'}, sort_keys=True)


def recording(folder):
    replies = {}
    for request, response in recorded_calls(folder):
        content = request['messages'][0]['content']
        if isinstance(content, list):
            content = ''.join(block['text'] for block in content)
        name = request['tools'][0]['name']
        identity = key(request['stage'], name, json.loads(content))
        if identity in replies:
            raise ValueError('Ambiguous recorded request')
        if response['stop_reason'] == 'tool_use':
            block, = [b for b in response['blocks'] if b.get('name') == name]
            result = block['input']
            for row in result.get('claims', result.get('decisions', [])):
                if 'analysis' in row:
                    row['reason'] = row.pop('analysis')
            replies[identity] = result
    return replies


def replay(cases, replies, store, run_id):
    counts = Counter(matched=0, missing=0)

    def respond(store, scope, run, provider, tool, context, system, stage, limit):
        result = replies.get(key(stage, tool['name'], context))
        if result is None:
            counts['missing'] += 1
            raise claim_checker.IncompleteStructuredResponse('No matching historical response.')
        counts['matched'] += 1
        return result

    rows = []
    provider = SimpleNamespace(name='anthropic', model='offline-replay')
    with patch.object(claim_checker, 'create_provider', return_value=provider), \
            patch.object(claim_checker, 'structured_result', respond):
        call = claim_checker.metered_calls(store, 'test', run_id, replies={})
        for c in cases:
            result = claim_checker.check_line(call, c['line'], c['cited_ids'], c['facts'], c['allowed_ids'],
                                              original_line=c['original'], cover_letter=c['kind'] == 'cover')
            rows.append(dict(id=c['id'], label=c['label'], verdict=result['verdict']))
    return rows, dict(counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('fixtures', type=Path)
    parser.add_argument('recording', type=Path)
    args = parser.parse_args()
    cases = load_cases(args.fixtures)
    baseline = json.loads((args.recording / 'results.json').read_text())['cases']
    print('historical', score(cases, baseline))
    replies = recording(args.recording)
    with TemporaryDirectory() as temp:
        store = Store(Path(temp))
        cold, calls = replay(cases, replies, store, 'cold')
        if not calls['matched']:
            raise ValueError('No matching requests in this recording')
        print('cold', score(cases, cold), 'uncached requests', calls)
        warm, calls = replay(cases, replies, store, 'repeat')
        print('repeat', score(cases, warm), 'uncached requests', calls)
        if warm != cold:
            raise ValueError('Decision drift after caching')


if __name__ == '__main__':
    try:
        main()
    except (KeyError, json.JSONDecodeError) as exc:
        raise SystemExit(f'Invalid review recording or fixtures ({type(exc).__name__})') from None

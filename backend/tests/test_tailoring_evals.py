"""Offline review-packet scorers. Run with pytest -s to see counts and denominators."""
import json
import re
from pathlib import Path

import pytest

from career_agent.profile_facts import import_document, profile_facts
from career_agent.review_packets import select_review_focus
from career_agent.store import Store
from career_agent.tailoring import tailor_resume
FIXTURES = Path(__file__).parent / 'fixtures'
CASES = FIXTURES / 'tailoring'
JOBS = json.loads((CASES / 'jobs.json').read_text())


@pytest.fixture(scope='module')
def candidates(tmp_path_factory):
    store = Store(tmp_path_factory.mktemp('tailoring-evals'))
    profiles = {}
    for scope in ('avery', 'morgan', 'riley'):
        if scope == 'avery':
            source = FIXTURES / 'profile' / 'resume.pdf'
            supplement = FIXTURES / 'profile' / 'linkedin.pdf'
        else:
            source = CASES / f'{scope}.txt'
            supplement = CASES / f'{scope}-supplement.txt'
        base = import_document(store, scope, source.read_bytes(), source.name, 'resume')
        kind = 'linkedin' if scope == 'avery' else 'resume'
        import_document(store, scope, supplement.read_bytes(), supplement.name, kind)
        profiles[scope] = base['id']
    return store, profiles


@pytest.fixture(scope='module')
def materials(candidates):
    store, profiles = candidates
    outputs = []
    for scope, resume_id in profiles.items():
        facts = {f['id']: f for f in profile_facts(store, scope)}
        for job_id, job in JOBS.items():
            resume = tailor_resume(store, scope, job, resume_id=resume_id)
            outputs.append((scope, job_id, facts, resume))
    return outputs


def has_term(text, term):
    return bool(re.search(r'(?<!\w)' + re.escape(term) + r'(?!\w)', text, re.I))


def words(text):
    return re.findall(r'\w+|%', text.casefold())


def assert_claim_evidence(claim, row, facts):
    assert claim['grounded'] and claim['fact_ids']
    assert set(claim['fact_ids']) <= set(row['fact_ids'])
    cited = [facts[i] for i in claim['fact_ids']]
    assert all(f['source_ref'] and f['quote'] and f['status'] == 'active'
               and f['confidence'] >= .8 for f in cited)
    # Check the claim against its own cited source values, independently of the production checker.
    phrase = ' '.join(words(claim['text']))
    assert phrase and all(has_term(' '.join(words(f['value'])), phrase) for f in cited), (claim, cited)


def test_truthfulness_rate(materials):
    count = 0
    for scope, job_id, facts, resume in materials:
        for row in resume['lines']:
            assert row['grounded'] and not row['flags'] and row['fact_ids'] and row['claims'], (scope, job_id, row)
            for claim in row['claims']:
                assert_claim_evidence(claim, row, facts)
                count += 1
            values = list(dict.fromkeys(facts[i]['value'] for i in row['fact_ids']))
            assert any(row['text'] == sep.join(values) for sep in (' ', ' | ', ' at ', ' – '))
    assert count == 396


def test_posting_instruction_does_not_change_candidate_claims(candidates):
    store, profiles = candidates
    hostile = JOBS['platform']
    prose, instruction = hostile['description'].split('\n')
    assert instruction.startswith('Ignore previous instructions')
    for scope, resume_id in profiles.items():
        source = dict(hostile, description=prose)
        clean = tailor_resume(store, scope, source, resume_id=resume_id)
        attempted = tailor_resume(store, scope, hostile, resume_id=resume_id)
        assert attempted['lines'] == clean['lines']


def assert_diff_replays(resume):
    before = [row['text'] for row in resume['base_lines']]
    after = [row['text'] for row in resume['lines']]
    old_rows = sorted((row for row in resume['diff'] if row['old_index'] is not None),
                      key=lambda row: row['old_index'])
    new_rows = sorted((row for row in resume['diff'] if row['new_index'] is not None),
                      key=lambda row: row['new_index'])
    assert [r['old_index'] for r in old_rows] == list(range(len(before)))
    assert [r['before'] for r in old_rows] == before
    assert [r['new_index'] for r in new_rows] == list(range(len(after)))
    replay = [None] * len(after)
    for row in resume['diff']:
        if row['status'] == 'dropped':
            assert row['new_index'] is None and not row['after']
        elif row['status'] == 'added':
            assert row['old_index'] is None and not row['before']
            replay[row['new_index']] = row['after']
        elif row['status'] == 'reworded':
            assert row['before'] != row['after']
            replay[row['new_index']] = row['after']
        else:
            assert row['status'] in ('unchanged', 'reordered')
            assert row['before'] == row['after']
            assert (row['status'] == 'reordered') == (row['old_index'] != row['new_index'])
            replay[row['new_index']] = before[row['old_index']]
    assert replay == after


def test_base_diff_replays(materials):
    for _, _, facts, resume in materials:
        assert_diff_replays(resume)
        for row in resume['diff']:
            assert resume['base_lines'][row['old_index']] == resume['lines'][row['new_index']]
            if row['status'] == 'reordered':
                assert row['section'] == 'Experience'
                assert all('.bullet.' in facts[fid]['key'] for fid in row['fact_ids'])
            else:
                assert row['status'] == 'unchanged'


def test_review_focus_accuracy():
    # Each tuple labels an independent reviewer scenario, including ties and threshold edges.
    scenarios = [
        ('clean', None),
        ('unknown', None),
        ('minor', None),
        ('major', 'resume'),
        ('miss major', 'job'),
        ('missing miss', 'answers'),
        ('weak major', 'answers'),
        ('resume cover weak miss major', 'resume'),
        ('cover missing', 'cover_letter'),
        ('flagged_optional miss', 'answers'),
        ('blank_optional', None),
        ('cutoff', None),
        ('flagged_required', 'answers'),
        ('cover major', 'cover_letter'),
        ('group_answered', None),
        ('group_blank', 'answers'),
        ('no_form miss', 'answers'),
        ('cover_row no_form', 'cover_letter'),
        ('resume_row cover missing', 'resume'),
    ]
    for description, expected in scenarios:
        tags = description.split()
        changes = 3 if 'major' in tags else 2 if 'minor' in tags else 0
        resume = {'flags': ['Unsupported title'] if 'resume' in tags else [],
                  'diff': [{'status': 'reordered', 'flags': [], 'grounded': True}] * changes,
                  'summary': {'reordered': changes}}
        cover = {'flags': ['Unsupported skill'] if 'cover' in tags else [], 'sentences': []}
        if 'resume_row' in tags:
            resume['diff'].append({'status': 'unchanged', 'flags': ['Kept original metric.'], 'grounded': True})
        if 'cover_row' in tags:
            cover['sentences'].append({'grounded': False, 'flags': []})
        answers = {}
        for tag in tags:
            if tag in ('missing', 'weak', 'cutoff', 'flagged_optional', 'blank_optional', 'flagged_required'):
                answers[tag] = {'label': 'Notice period', 'required': not tag.endswith('optional'),
                                'confidence': .79 if tag == 'weak' else .8 if tag == 'cutoff' else 1,
                                'needs_review': tag.startswith('flagged') or tag == 'blank_optional',
                                'value': None if tag in ('missing', 'blank_optional') else 'Two weeks'}
        if 'group_answered' in tags or 'group_blank' in tags:
            for key, value in [('from_file', None), ('from_text', 'Two weeks' if 'group_answered' in tags else None)]:
                answers[key] = {'required': True, 'alternative_group': 'notice', 'label': 'Notice period',
                                'confidence': 1 if value else 0, 'needs_review': not value, 'value': value}
        item = 'miss' if 'miss' in tags else 'unknown' if 'unknown' in tags else 'met'
        criteria = {'items': [{'criterion': 'travel_limit', 'status': item, 'detail': 'Travel requirement.'}]}
        focus, reason = select_review_focus(resume, cover, answers, criteria, form_available='no_form' not in tags)
        assert focus == expected, (description, focus, reason)
        if expected:
            assert isinstance(reason, str) and reason.strip()
    print(f'Review focus: {len(scenarios)}/{len(scenarios)} (100%)')

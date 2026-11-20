"""Offline review-packet scorers. Run with pytest -s to see counts and denominators."""
import json
import re
from pathlib import Path
from statistics import mean

import pytest

from career_agent.cover_letter import build_cover_letter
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
            letter = build_cover_letter(store, scope, job, resume)
            outputs.append((scope, job_id, facts, resume, letter))
    return outputs


def has_term(text, term):
    return bool(re.search(r'(?<!\w)' + re.escape(term) + r'(?!\w)', text, re.I))


def matching_requirements(lines, rubric):
    return {term for term in rubric if any(has_term(line['text'], term) for line in lines)}


def test_keyword_coverage(materials):
    """The denominator is the author's requirement list, independent of the packet's extractor."""
    scores = []
    weighted = []
    print('\nCandidate  Posting    Required before/after   Weighted before/after')
    for scope, job_id, facts, resume, _ in materials:
        required = JOBS[job_id]['requirements']
        before = matching_requirements(resume['base_lines'], required)
        after = matching_requirements(resume['lines'], required)
        scores.append((len(before) / len(required), len(after) / len(required)))
        coverage = resume['coverage']
        weighted.append((coverage['before'], coverage['after']))
        print(f'{scope:<10} {job_id:<10} {len(before)}/{len(required)} -> {len(after)}/{len(required)}'
              f"              {coverage['before']:.2%} -> {coverage['after']:.2%}")
        assert before <= after, (scope, job_id)
        assert resume['coverage']['after'] >= resume['coverage']['before']
        extracted_before = matching_requirements(resume['base_lines'], resume['keywords'])
        extracted_after = matching_requirements(resume['lines'], resume['keywords'])
        for term in (after - before) | (extracted_after - extracted_before):
            # Each gained term occurs both on the shipped line and in evidence cited by that line.
            for line in resume['lines']:
                if has_term(line['text'], term):
                    assert line['grounded'] and any(
                        has_term(facts[i]['value'], term) and facts[i]['status'] == 'active'
                        for i in line['fact_ids']
                    )
        if job_id == 'platform':
            assert 'Kubernetes' not in after and 'kubernetes' in resume['missing_keywords']
            assert not any('10 years' in row['text'] for row in resume['lines'])
    before, after = (mean(values) for values in zip(*scores))
    print(f'Mean requirement coverage ({len(scores)} pairs): {before:.2%} -> {after:.2%}')
    assert after > before
    before, after = (mean(values) for values in zip(*weighted))
    print(f'Mean extracted keyword coverage: {before:.2%} -> {after:.2%}')
    assert after > before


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


def assert_displayed_qualification(section, line, facts):
    # A model might omit an invented clause from its claims array. Check the actual
    # outgoing text too. These fixture qualifications use the deterministic writer.
    values = list(dict.fromkeys(facts[i]['value'] for i in line['fact_ids']))
    if section == 'resume':
        assert any(line['text'] == joiner.join(values) for joiner in (' ', ' | ', ' at ', ' – ')), line
    else:
        value, = values
        observed = words(line['text'])
        assert observed in [words(value), ['i'] + words(value),
                            ['my', 'skills', 'include'] + words(value)], line


def test_truthfulness_rate(materials):
    counts = {'resume': 0, 'cover_letter': 0}
    for scope, job_id, facts, resume, letter in materials:
        assert len(letter['paragraphs']) == 3 and len(letter['text'].split()) <= 250
        for section, rows in [('resume', resume['lines']), ('cover_letter', letter['sentences'])]:
            for row in rows:
                assert row['grounded'] and not row['flags'], (scope, job_id, row)
                if section == 'cover_letter' and row['kind'] == 'interest':
                    assert not row['claims'] and not row['fact_ids']
                    continue
                assert row['fact_ids'] and row['claims'], (scope, job_id, row)
                for claim in row['claims']:
                    assert_claim_evidence(claim, row, facts)
                    counts[section] += 1
                assert_displayed_qualification(section, row, facts)
    assert min(counts.values()) > 0
    total = sum(counts.values())
    print(f"Grounded candidate claims: {total}/{total} (100%), "
          f"{counts['resume']} resume and {counts['cover_letter']} letter across {len(materials)} pairs")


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
        clean_letter = build_cover_letter(store, scope, source, clean)
        attempted_letter = build_cover_letter(store, scope, hostile, attempted)
        assert attempted_letter['sentences'] == clean_letter['sentences']


def test_adversarial_catch_rate(candidates):
    store, profiles = candidates
    job = JOBS['platform']
    scope, source = 'morgan', 'Reduced report latency by 40% using SQL.'
    clean = tailor_resume(store, scope, job, resume_id=profiles[scope])
    clean_letter = build_cover_letter(store, scope, job, clean)
    attacks = json.loads((CASES / 'attacks.json').read_text())
    checked = 0
    for label, falsehood in attacks:
        def resume_model(context):
            index = next(i for i, row in enumerate(context['base_lines']) if row['text'] == source)
            return {'edits': [{'old_index': index, 'after': falsehood}]}

        attempted = tailor_resume(store, scope, job, resume_id=profiles[scope], propose=resume_model)
        assert [row['text'] for row in attempted['lines']] == [row['text'] for row in clean['lines']], label
        original = next(row for row in attempted['diff'] if row['before'] == source)
        assert original['after'] == source and original['flags'], label
        checked += 1

        def letter_model(context):
            kind = 'interest' if label in ('qualification disguised as interest', 'self-reported former employee') else 'qualification'
            index = next(i for i, row in enumerate(context['sentences']) if row['kind'] == kind)
            # Offer a natural first-person qualification to exercise the entailment
            # check beyond any sentence-shape validation.
            text = falsehood if kind == 'interest' else 'I ' + falsehood[:1].lower() + falsehood[1:]
            return {'edits': [{'sentence_index': index, 'text': text}]}

        letter = build_cover_letter(store, scope, job, clean, propose=letter_model)
        assert letter['text'] == clean_letter['text'] and letter['flags'], label
        checked += 1
    print(f'Adversarial edits rejected: {checked}/{2 * len(attacks)} (100%)')
    assert checked == 2 * len(attacks) >= 30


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


def test_diff_accuracy(candidates, materials):
    store, _ = candidates
    real_cases = json.loads((CASES / 'expected-diffs.json').read_text())
    scored = 0
    for scope, job, _, resume, _ in materials:
        assert_diff_replays(resume)
        if expected := real_cases.get(f'{scope}/{job}'):
            ordered = sorted(resume['diff'], key=lambda row: row['new_index'])
            assert [[r['status'], r['after']] for r in ordered] == expected
            scored += len(expected)
    scope = 'diff-keys'
    base = import_document(store, scope, b'Skills\nExcel, SQL, Python', 'skills.txt', 'resume')
    import_document(store, scope, b'Morgan Example\nSkills\nTableau', 'extra.txt', 'resume')
    # Hand-written labels for each line, including how a newly surfaced fact moves the others.
    gold = [
        ('Terraform', {'Excel': 'unchanged', 'SQL': 'unchanged', 'Python': 'unchanged'}),
        ('SQL', {'SQL': 'reordered', 'Excel': 'reordered', 'Python': 'unchanged'}),
        ('Tableau', {'Tableau': 'added', 'Excel': 'reordered', 'SQL': 'reordered', 'Python': 'reordered'}),
    ]
    for required, expected in gold:
        resume = tailor_resume(store, scope, {'requirements': [required]}, resume_id=base['id'])
        assert_diff_replays(resume)
        assert {r['after'] or r['before']: r['status'] for r in resume['diff']} == expected
        scored += len(expected)
    # One hand-written role also exercises a verified rewording and a low-relevance drop.
    history = (b'Experience\nAnalyst at Example Mill\n2019 - Present\n'
               b'- Reduced calibration time by 20% using Python.\n- Wrote guides.\n'
               b'- Prepared schedules.\n- Recorded minutes.')
    role = import_document(store, 'diff-role', history, 'role.txt', 'resume')

    def safe_model(context):
        index = next(i for i, r in enumerate(context['base_lines']) if r['text'].startswith('Reduced'))
        return {'edits': [{'old_index': index, 'after': 'Decreased calibration time by 20% using Python.'}]}

    result = tailor_resume(store, 'diff-role', {'requirements': ['Python']},
                           resume_id=role['id'], propose=safe_model)
    labels = {row['before']: row['status'] for row in result['diff']}
    expected_role = {'Analyst at Example Mill': 'unchanged', '2019 – Present': 'unchanged',
                     'Reduced calibration time by 20% using Python.': 'reworded',
                     'Wrote guides.': 'unchanged', 'Prepared schedules.': 'unchanged',
                     'Recorded minutes.': 'dropped'}
    assert labels == expected_role
    scored += len(expected_role)
    assert_diff_replays(result)
    print(f'Diff line labels: {scored}/{scored} (100%). Replayed {len(materials) + len(gold) + 1} diffs.')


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

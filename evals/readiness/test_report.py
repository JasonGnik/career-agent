import json
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from report import summarize


HEADER = 'id,verdict,correctness,reason,detail,challenge,bucket\n'
PASS = 'a,pass,correct,ready,observed,no,verified\n'
FAIL = 'a,fail,unverified,missing_answer,required entry blank,no,product\n'


def prepare_round(root, lines, revision='abcdef0'):
    root.mkdir(exist_ok=True)
    rows = []
    for key in sorted({line.split(',')[0] for line in lines}):
        case = root / key / 'complete'
        case.mkdir(parents=True, exist_ok=True)
        (case / 'outcome.json').write_text('{"submit_clicked":false}')
        (case / 'validated.png').write_bytes(b'fixture')
        (case / 'inputs.json').write_text('{"answers":{"name":"test"}}')
        (case / 'dom.json').write_text('{"fields":[{"type":"submit"}]}')
        (case / 'pipeline.json').write_text('{"prep":"needs_you","draft":{"drafted":1},"apply":"accepted"}')
        rows.append(dict(id=key, url=f'https://example.test/{key}', ats='example', domain='sales'))
    (root / 'manifest.json').write_text(json.dumps(dict(revision=revision, rows=rows)))
    (root / 'grades.csv').write_text(HEADER + ''.join(lines))
    return root


def test_rejects_missing_duplicate_stale_or_mislabeled_grades(tmp_path):
    root = prepare_round(tmp_path, [FAIL])
    for body in ('', FAIL * 2, FAIL.replace('product', 'dead'), FAIL.replace('missing_answer', 'approval_missing'),
                 PASS.replace('verified', 'fact'), PASS.replace('correct', 'unknown')):
        (root / 'grades.csv').write_text(HEADER + body)
        with pytest.raises(ValueError):
            summarize(root)


def test_snapshot_approval_cannot_replace_current_pipeline(tmp_path):
    root = prepare_round(tmp_path, [PASS])
    case = root / 'a' / 'complete'
    (case / 'review.json').write_text('{"accepted_at":"2026-01-01"}')
    for stage, value in [('prep', 'unsupported'), ('draft', None), ('apply', 'rejected')]:
        pipeline = dict(prep='ready', draft={}, apply='accepted')
        pipeline[stage] = value
        (case / 'pipeline.json').write_text(json.dumps(pipeline))
        with pytest.raises(ValueError):
            summarize(root)


def test_correctness_is_separate_and_only_dead_rows_leave_denominator(tmp_path, capsys):
    root = prepare_round(tmp_path, [
        PASS.replace('correct', 'wrong'), 'b,pass,correct,ready,,no,verified\n',
        'c,fail,unverified,closed,,unknown,dead\n', 'd,fail,unverified,no_adapter,,unknown,unsupported\n',
        'e,fail,unverified,security_page,,yes,security\n', 'f,fail,unverified,missing_fact,,no,fact\n',
        'g,fail,wrong,missing_answer,,no,product\n'])
    (root / 'e/complete/events.jsonl').write_text('{"event":"needs_captcha"}\n' * 2)
    summarize(root)
    output = capsys.readouterr().out
    for group in ['sales', 'example']:
        assert f'| {group} | 1 | 2/6 (33.33%) | 1/6 (16.67%) | 1/6 (16.67%) | 1/6 (16.67%) | 1/6 (16.67%) |' in output
    assert '| product | missing_answer | 1 | answers |' in output


def test_compare_tracks_changes_only_on_common_live_rows(tmp_path, capsys):
    first = prepare_round(tmp_path / 'one', [PASS, 'b,pass,correct,ready,,no,verified\n'])
    second = prepare_round(tmp_path / 'two', [FAIL, 'b,fail,unverified,closed,,unknown,dead\n'], 'abcdef1')
    third = prepare_round(tmp_path / 'three', [PASS, 'b,fail,unverified,closed,,unknown,dead\n'], 'abcdef2')
    (second / 'attribution.csv').write_text('id,pr,evidence\na,#123,paired-rerun\n')
    summarize(first, second, third)
    output = capsys.readouterr().out
    assert 'Gains 0. Regressions 1.' in output
    assert 'Gains 1. Regressions 0.' in output
    assert '1/1 (100.00%) to 0/1 (0.00%)' in output
    assert '| a | example | missing_answer | answers | #123 (paired-rerun) |' in output
    assert '| b | example |' not in output
    with pytest.raises(ValueError):
        summarize(first, prepare_round(tmp_path / 'mismatch', [PASS]))


def test_regression_in_correctness_is_reported_even_when_verified(tmp_path, capsys):
    first = prepare_round(tmp_path / 'one', [PASS])
    second = prepare_round(tmp_path / 'two', [PASS.replace('correct', 'wrong')])
    summarize(first, second)
    output = capsys.readouterr().out
    assert 'Gains 0. Regressions 0.' in output
    assert '| a | example | wrong answer | answers | Unattributed |' in output


def test_dead_only_round_has_no_percentage(tmp_path, capsys):
    root = prepare_round(tmp_path, ['a,fail,unverified,closed,,unknown,dead\n'])
    summarize(root)
    assert '| example | 1 | n/a | n/a | n/a | n/a | n/a |' in capsys.readouterr().out


def test_capture_rechecks_conditional_questions_after_blur():
    with sync_playwright() as pw, pw.chromium.launch(headless=True) as browser:
        page = browser.new_page()
        page.set_content("""<input required onblur="setTimeout(() => {
            let field = document.createElement('input')
            field.required = true
            document.body.appendChild(field)
        }, 10)" oninvalid="window.validated=true"><button disabled>Submit</button>""")
        page.locator('input').focus()
        snapshot = page.evaluate(Path(__file__).with_name('dom.js').read_text())
        assert page.evaluate('window.validated')
        assert sum(bool(f['invalid']) for f in snapshot['fields']) == 2
        assert snapshot['fields'][1]['disabled']


def test_budget_denial_is_not_missing_answer(tmp_path):
    root = prepare_round(tmp_path, [FAIL])
    (root / 'a/complete/budget-denied').touch()
    with pytest.raises(ValueError, match='reservation denied'):
        summarize(root)

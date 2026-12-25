import json
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from report import summarize


def test_report_requires_independent_grades_and_complete_evidence(tmp_path, capsys):
    case = tmp_path / 'a' / 'complete'
    case.mkdir(parents=True)
    (case / 'outcome.json').write_text('{"status":"dry_run_filled","submit_clicked":false}')
    row = dict(id='a', ats='example', domain='sales')
    (tmp_path / 'manifest.json').write_text(json.dumps(dict(revision='abc', rows=[row])))
    grades = tmp_path / 'grades.csv'
    header = 'id,verdict,correctness,reason,detail,challenge\n'
    fail = 'a,fail,unverified,missing evidence,mechanical=fail,unknown\n'
    for body in ('', fail * 2, 'a,pass,correct,ok,mechanical=pass,no\n'):
        grades.write_text(header + body)
        with pytest.raises(ValueError):
            summarize(tmp_path)
    grades.write_text(header + fail)
    summarize(tmp_path)
    assert '0/1 verified' in capsys.readouterr().out
    for name in ('inputs.json', 'validated.png'):
        (case / name).touch()
    (case / 'dom.json').write_text('{"fields":[{"type":"submit"}]}')
    (case / 'review.json').write_text('{"accepted_at":"2026-01-01"}')
    grades.write_text(header + 'a,pass,correct,ok,mechanical=pass,no\n')
    summarize(tmp_path)
    assert '1/1 verified' in capsys.readouterr().out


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

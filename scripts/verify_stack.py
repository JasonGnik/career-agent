"""Drive a fresh verify-career-agent seed with real storage and offline employers.

After the skill's Launch, run from the repo root:
xvfb-run -a backend/.venv/bin/python scripts/verify_stack.py "$work" "$evidence" --web-port 3301
Use the keyless launch. --search additionally runs a Freehire search with live reads enabled.
"""
import argparse
import csv
import json
import os
import re
import sqlite3
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def counts(work):
    with sqlite3.connect(f'file:{work}/data/application.db?mode=ro', uri=True) as db:
        return dict(db.execute("""
            SELECT kind, count(*) FROM records WHERE kind='submission_attempt'
              OR (kind='application' AND json_extract(payload,'$.status')='submitted')
            GROUP BY kind
        """))


def run(page, work, out, search, report):
    def request(path):
        return page.request.get(path, headers={'x-career-desktop': os.environ['CAREER_LOCAL_KEY']}, max_redirects=0)

    def get(path):
        response = request('/api/' + path)
        assert response.ok, (path, response.status)
        return response.json()

    def deck():
        data = get('apply-deck')
        if data['submit_enabled'] is not False:
            raise RuntimeError('Submission must be disabled')
        return {row['finder_id']: row for row in data['cards']}

    def capture(name):
        page.screenshot(path=out / (name + '.png'), full_page=True)
        (out / (name + '.txt')).write_text(page.locator('body').inner_text())

    def button(name):
        return page.get_by_role('button', name=name, exact=True)

    def label(name):
        return page.get_by_label(name, exact=True)

    def detail(job):
        return get(f'apply-deck/{job}/detail')

    def dry_run(job, company, fields):
        card = deck()[job]
        expect(page.get_by_role('article')).to_contain_text(company)
        if card['offline'] is not True or card['job']['company'] != company:
            raise RuntimeError('Expected an offline fixture')
        button('Yes — Dry run').click()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            result = detail(job)
            if result['status'] == 'dry_run_filled':
                break
            time.sleep(.15)
        assert result['status'] == 'dry_run_filled', result.get('reason')
        assert result['submit_clicked'] is False and result['authorized_submit'] is False
        observed = {row['label']: row for row in result['readback']}
        for key, value in fields.items():
            assert observed[key]['status'] == ('blank' if value is None else 'filled'), key
            assert observed[key]['value'] == value, key
        report[company] = dict(reason=result['reason'], fields=len(fields),
                               filled=sum(v is not None for v in fields.values()))

    assert get('health') == {'status': 'ok', 'mode': 'local-only'}
    assert set(deck()) == {1, 2, 3, 4}
    report['before'] = counts(work)
    assert report['before'] == {'application': 1}
    assert not get('profile/intake').get('model')
    report['journeys'] = journeys = {}
    page.goto('/')
    review = page.get_by_role('link', name=re.compile('^(Application review|Review)$'))
    expect(review).to_be_visible()
    capture('home')
    start = time.monotonic()
    review.click()
    button(re.compile('^Application answers')).click()
    expect(page.get_by_role('heading', name='No questions need your answer')).to_be_visible()
    expect(page.get_by_role('complementary', name='Application actions')).to_contain_text('Resume')
    dry_run(1, 'Example Studio', {'First name': 'Taylor', 'Resume': ['dry-run-resume.pdf'],
                                  'Cover letter': ['dry-run-cover-letter.pdf']})
    report['first_dry_run'] = dict(seconds=round(time.monotonic() - start, 3),
                                   clicks=page.evaluate('Number(sessionStorage.clicks)'))
    expect(page.get_by_role('article')).to_contain_text('Intercom')
    capture('brief')
    button('Next card').click()
    assert deck()[3]['status'] == 'needs_you'
    email = re.search(r'\S+@example\.\w+', (work / 'verification-resume.txt').read_text())[0]
    dry_run(2, 'Example Instruments', {'Given Name': 'Taylor', 'Email': email,
            'Resume/CV': 'dry-run-resume.pdf', 'Additional comments': None,
            'Veteran status': 'I do not wish to answer', 'Disability status': 'I do not want to answer'})
    assert 'Reached Workday Review' in report['Example Instruments']['reason']
    assert 'Submit clicks 0' in detail(2)['readback'][-1]['value']
    page.reload()
    button(re.compile('^Application answers')).click()
    answers = detail(3)['answers']
    expected = {'first': 'Taylor', 'consent': None, 'ordinary': None, 'work': 'Yes',
                'export': 'no', 'followup': 'na'}
    assert {k: answers[k]['value'] for k in expected} == expected
    capture('answers')
    motivation = 'I want to help teams build customer-service automation workflows.'
    question = label('Why are you interested in working at Intercom?')
    question.fill(motivation)
    button('Save edits').click()
    expect(button('Save edits')).to_have_count(0)
    page.reload()
    button(re.compile('^Application answers')).click()
    expect(page.get_by_role('complementary', name='Application actions')).to_contain_text(motivation)
    button('No').click()
    button('Location').click()
    expect(page.get_by_text('No jobs to review.')).to_be_visible()
    assert 3 not in deck()
    journeys['review'] = 'PASS: dry run, six fact and choice checks, manual answer, skip. No model draft.'
    page.get_by_role('link', name='Edit weekly target').click()
    expect(label('Weekly target')).to_be_in_viewport()
    button(re.compile('^Email ')).click()
    label('Email').fill('changed@example.com')
    button('Save answer').click()
    expect(button(re.compile('^Email changed@example.com'))).to_be_visible()
    page.get_by_text('Cover letter template', exact=True).click()
    label('Cover letter template').fill('Hello {company}')
    button('Save template').click()
    expect(page.get_by_text('Template saved.')).to_be_visible()
    page.reload()
    expect(button(re.compile('^Email changed@example.com'))).to_be_visible()
    page.get_by_text('Cover letter template', exact=True).click()
    expect(label('Cover letter template')).to_have_value('Hello {company}')
    page.goto('/apply/activity')

    def expand(company):
        row = page.locator('details').filter(has_text=company)
        row.locator('summary').click()
        return row

    manual = expand('Manual Studio')
    expect(manual.get_by_role('link', name='Open job posting')).to_have_attribute(
        'href', 'https://example.icims.com/jobs/104')
    letter = label('Proposed cover letter')
    assert letter.input_value().strip() == 'Hello Manual Studio'
    button('Copy proposed cover letter').click()
    expect(page.get_by_text('Copied', exact=True)).to_be_visible()
    assert page.evaluate('navigator.clipboard.readText()') == letter.input_value()
    journeys['setup'] = 'PASS: Workday review, edited email and letter, manual iCIMS copy.'
    for name in ('Example Studio', 'Example Instruments'):
        link = expand(name).get_by_role('link', name='Screenshot')
        url = link.get_attribute('href')
        assert url.startswith('/api/apply-deck/')
        image = request(url)
        assert image.ok and image.headers['content-type'].startswith('image/')
        (out / (name + '.png')).write_bytes(image.body())
    expect(expand('Intercom')).to_contain_text('Location')
    page.get_by_role('link', name='Tracker', exact=True).click()
    table = page.get_by_role('table', name='Applications')
    companies = table.get_by_role('rowheader')
    for status in ('Applied', 'Interview', 'Offer', 'Rejected'):
        button(status).click()
        expect(companies).to_have_text(['Fixture ' + ('Submitted' if status == 'Applied' else status)])
    button('All 4').click()
    expect(companies).to_have_count(4)
    expect(table).not_to_contain_text('Example Studio')
    expect(page.get_by_role('img', name=re.compile('Application outcomes'))).to_be_visible()
    expect(page.get_by_role('region', name='Application pipeline')).to_have_count(0)
    capture('tracker')
    journeys['tracker'] = 'PASS: four filters, separate history, two dry-run screenshots, skip reason.'
    page.goto('/finder/label')
    first = page.get_by_role('heading', level=1).inner_text()
    page.keyboard.press('y')
    expect(page.get_by_role('heading', level=1)).not_to_have_text(first)
    page.keyboard.press('n')
    expect(page.get_by_text('All caught up.')).to_be_visible()
    page.reload()
    expect(page.get_by_text(re.compile('2 jobs labeled'))).to_be_visible()
    with (work / 'data/evals/labels.csv').open() as f:
        assert {r['label'] for r in csv.DictReader(f)} == {'yes', 'no'}
    assert set(deck()) == {1, 2, 4}
    journeys['label'] = 'PASS: Y/N persist with no new pipeline entries.'
    page.goto('/interview')
    label('Resume file').set_input_files(work / 'verification-resume.pdf')
    expect(page.get_by_text('verification-resume.pdf')).to_be_visible()
    page.get_by_role('link', name='View profile').click()
    button(re.compile('Legal name Taylor')).click()
    label('Legal name').fill('Taylor Sample')
    button('Save answer').click()
    expect(button(re.compile('Legal name Taylor Sample'))).to_be_visible()
    page.reload()
    expect(button(re.compile('Legal name Taylor Sample'))).to_be_visible()
    capture('interview')
    journeys['interview'] = 'PASS: résumé upload and manual edit persist. No model interview.'
    page.goto('/finder')
    button('Change search filters').click()
    button('+ Add role').click()
    entry = label('Search or add a role')
    entry.fill('QA Automation Engineer')
    entry.press('Enter')
    expect(button('QA Automation Engineer')).to_have_attribute('aria-pressed', 'true')
    with page.expect_response(lambda response: response.url.endswith('/finder/criteria') and
                              response.request.method == 'PUT') as saved:
        page.get_by_role('combobox', name='Posted within').select_option(label='24 hours')
    assert saved.value.ok
    page.reload()
    button('Change search filters').click()
    expect(button('QA Automation Engineer')).to_have_attribute('aria-pressed', 'true')
    expect(button('Remote')).to_have_attribute('aria-pressed', 'true')
    capture('finder')
    journeys['finder'] = 'PARTIAL: criteria persist. Search disabled.'
    if search:
        assert get('finder/status')['ready'] and get('finder/criteria?view=selections')['routes'] == ['freehire_search']
        button('Find new jobs').click()
        expect(page.get_by_text(re.compile('Finding jobs')).first).to_be_visible()
        expect(page.get_by_role('heading', name='Finding jobs')).to_have_count(0, timeout=120_000)
        latest = get('finder/runs/latest')
        report['finder'] = latest['outcome']
        assert latest['status'] == 'completed' and latest['outcome']['failed_feeds'] == 0
        assert latest['outcome']['cost_usd'] == 0
        capture('results')
        page.get_by_role('link', name='Review', exact=True).click()
        expect(page).to_have_url(re.compile('/apply'))
        expect(page.get_by_role('group', name='Filter review cards')).to_be_visible()
        report['preparation'] = get('finder/runs/latest')['preparation']
        journeys['finder'] = 'PASS: criteria persist, Freehire search finishes and review opens.'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path)
    parser.add_argument('evidence', type=Path)
    parser.add_argument('--web-port', type=int, required=True)
    parser.add_argument('--search', action='store_true')
    args = parser.parse_args()
    work, out = args.work.resolve(), args.evidence
    if not __debug__:
        parser.error('Run without Python optimizations so all verification checks are active.')
    if re.search(r':0*4(?:\.\d+)?$', os.getenv('DISPLAY', '')):
        parser.error('Use xvfb-run -a or unset DISPLAY.')
    if ('CAREER_ALLOW_SUBMIT' in os.environ or args.web_port in (3000, 8000)
            or not work.name.startswith('verify-career-agent.') or not (work / 'seed/deck-offline').is_dir()):
        parser.error('Use the disposable verification stack with submission disabled.')
    out.mkdir(parents=True, exist_ok=True)
    base = f'http://127.0.0.1:{args.web_port}'
    report = {'errors': []}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not os.environ.get('DISPLAY'))
        context = browser.new_context(base_url=base, service_workers='block',
                                      permissions=['clipboard-read', 'clipboard-write'], record_video_dir=out)
        context.tracing.start(screenshots=True, snapshots=True)
        context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base + '/')
                      else route.abort())
        context.route(base + '/api/**', lambda route: route.fulfill(response=route.fetch(
            headers={**route.request.headers, 'x-career-desktop': os.environ['CAREER_LOCAL_KEY']}, max_redirects=0)))
        context.add_init_script("addEventListener('click', () => sessionStorage.clicks = Number(sessionStorage.clicks || 0) + 1, true)")
        page = context.new_page()
        page.set_default_timeout(10_000)
        page.on('pageerror', lambda error: report['errors'].append(str(error)))
        try:
            run(page, work, out, args.search, report)
        except Exception as exc:
            report['failure'] = str(exc)
            (out / 'failure.txt').write_text(page.locator('body').aria_snapshot())
            raise
        finally:
            report['after'] = counts(work)
            (out / 'report.json').write_text(json.dumps(report, indent=2))
            print(report, flush=True)
            context.tracing.stop(path=out / 'trace.zip')
            context.close()
            browser.close()
            if 'before' in report:
                assert report['before'] == report['after'] and not report['errors']


if __name__ == '__main__':
    main()

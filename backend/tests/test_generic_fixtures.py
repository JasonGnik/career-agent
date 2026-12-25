from pathlib import Path

import pytest

from career_agent import deck_browser, generic_application, generic_walk
from career_agent.generic_application import parse_deck_posting

ROOT = Path(__file__).parent / 'fixtures' / 'generic'
PROFILE = dict(first_name='Alex', last_name='Example', full_name='Alex Example',
               email='alex@example.invalid', phone='3125550142',
               street_address='100 Example Street', city='Chicago', state='Illinois',
               postal_code='60601', country='United States',
               linkedin_url='https://www.linkedin.com/in/alex-example',
               answer_preferences={'draft_unverified': True}, eeo={})
CASES = [
    ('workday', 'https://example.wd1.myworkdayjobs.com/en-US/External/job/Engineer_R1'),
    ('icims', 'https://careers-example.icims.com/jobs/1234/engineer/job'),
    ('taleo', 'https://example.taleo.net/careersection/2/jobdetail.ftl?job=21'),
    ('oracle', 'https://example.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX/job/1'),
    ('successfactors', 'https://career4.successfactors.com/career?company=example'),
    ('smartrecruiters', 'https://jobs.smartrecruiters.com/Example/744000165239285-engineer'),
    ('jobvite', 'https://jobs.jobvite.com/example/job/A12/apply'),
    ('bamboohr', 'https://example.bamboohr.com/careers/21'),
    ('custom', 'https://careers.example.org/positions/88'),
]


@pytest.fixture
def employer(monkeypatch, tmp_path):
    original = deck_browser.open_browser
    state = {'html': '', 'requests': []}

    def open_browser(pw, *, live):
        assert not live
        browser, _ = original(pw, live=False)
        context = browser.new_context(service_workers='block')

        def serve(route):
            state['requests'].append((route.request.method, route.request.url))
            route.fulfill(content_type='text/html; charset=utf-8', body=state['html'])

        context.route('**/*', serve)
        return browser, context

    monkeypatch.setattr(deck_browser, 'open_browser', open_browser)
    monkeypatch.setattr(generic_application.socket, 'getaddrinfo',
                        lambda *a, **kw: [(None, None, None, None, ('8.8.8.8', 443))])
    resume = tmp_path / 'resume.pdf'
    resume.write_bytes(b'%PDF-1.4 synthetic resume')
    state['resume'] = resume
    return state


@pytest.mark.parametrize('ats, url', CASES)
def test_each_fixture_reaches_review_without_submitting(employer, ats, url):
    employer['html'] = (ROOT / f'{ats}.html').read_text()
    posting = parse_deck_posting(url)
    assert posting and posting.ats == ats
    with generic_application.guarded_page() as page:
        page.goto(url, wait_until='domcontentloaded')
        result = generic_walk.walk(page, posting, PROFILE, {'resume': employer['resume']},
                                   dict(company='Example Studio', title='Engineer', url=url))
        sent = page.evaluate("() => document.body.dataset.sent || ''")
    assert result['status'] == 'review', (ats, result)
    assert not result['submit_clicked']
    assert sent == ''
    assert all(method == 'GET' for method, _ in employer['requests'])


@pytest.mark.parametrize('ats, url, fixture', [
    ('jobvite', 'https://jobs.jobvite.com/example/job/A12/apply', 'jobvite-custom.html'),
    ('workable', 'https://apply.workable.com/example/j/A12/apply/', 'workable-custom.html'),
])
def test_required_custom_questions_are_drafted_and_reach_review(employer, ats, url, fixture):
    employer['html'] = (ROOT / fixture).read_text()
    posting = parse_deck_posting(url)
    calls = []

    def ask(questions, facts):
        calls.append([question['label'] for question in questions])
        return {question['id']: 'Example Editor' for question in questions}, dict(
            input_tokens=12, output_tokens=4, cache_creation_input_tokens=0, cache_read_input_tokens=0)

    with generic_application.guarded_page() as page:
        page.goto(url, wait_until='domcontentloaded')
        result = generic_walk.walk(
            page, posting, PROFILE, {}, dict(company='Example Studio', title='Engineer', url=url),
            model=dict(ask=ask), interview={'degree.held': 'bachelor'})
        values = page.locator('input').evaluate_all('els => els.map(el => el.value)')
        sent = page.evaluate("() => document.body.dataset.sent || ''")
    assert result['status'] == 'review', result
    assert calls == [['Which editor do you use?']]
    assert 'Example Editor' in values
    assert all(page_result['readback'] for page_result in result['pages'])
    assert all(row.get('raw_value') for row in result['pages'][0]['readback'])
    assert not result['submit_clicked'] and sent == ''
    assert all(method == 'GET' for method, _ in employer['requests'])

"""Finder never needs a browser or a candidate credential to check a posting."""
import httpx
import pytest

from career_agent.finder.criteria import JobRecord
from career_agent.finder.probe import is_live

GREENHOUSE = 'https://job-boards.greenhouse.io/example/jobs/42'
ASHBY_ID = '12345678-1234-1234-1234-123456789abc'
ICIMS = 'https://example.icims.com/jobs/42/engineer/job'


def probe(url, *responses):
    replies = iter(responses)

    def send(request):
        assert request.method == 'GET'
        assert 0 < request.extensions['timeout']['read'] <= 3
        response = next(replies)
        if isinstance(response, Exception):
            raise response
        return response

    job = JobRecord('Example', 'Engineer', 'Chicago', url, None, '', 'freehire_search', 'freehire')
    result = is_live(job, transport=httpx.MockTransport(send))
    assert next(replies, None) is None
    return result


@pytest.mark.parametrize('url', [
    'https://www.linkedin.com/jobs/view/123456', 'https://linkedin.com/jobs/42',
    'https://127.0.0.1/jobs/42', 'https://job-boards.greenhouse.io@localhost/example/jobs/42',
    'https://boards.greenhouse.io.evil.example/example/jobs/42',
    'https://jobs.lever.co/example', 'https://job-boards.greenhouse.io/example',
    'https://example.icims.com/jobs/search', 'https://freehire.me/jobs/sample',
])
def test_untrusted_or_generic_urls_never_requested(url):
    assert not probe(url)


@pytest.mark.parametrize('response', [
    httpx.Response(404), httpx.Response(410), httpx.Response(429),
    httpx.Response(302, headers={'location': '/example'}),
    httpx.ReadTimeout('unreachable'),
    httpx.Response(200, json=dict(id=43, title='Engineer')),
    httpx.Response(200, json=dict(id=42, title='Engineer', application_deadline='2020-04-01T00:00:00Z')),
    httpx.Response(200, json=dict(id=42, title='Engineer', content='Sorry, we are no longer accepting applications.')),
    httpx.Response(200, json=dict(id=42, title='Engineer', status='closed')),
])
def test_no_fallback_after_definite_closure_rate_limit_or_timeout(response):
    assert not probe(GREENHOUSE, response)


def test_read_only_ats_status():
    assert probe(GREENHOUSE, httpx.Response(200, json=dict(id=42, title='Engineer')))
    assert probe('https://jobs.lever.co/example/abc', httpx.Response(200, json=dict(id='abc', text='Engineer')))
    url = f'https://jobs.ashbyhq.com/example/{ASHBY_ID}/application'
    for listed in [True, False]:
        row = dict(id=ASHBY_ID, title='Engineer', isListed=listed)
        assert probe(url, httpx.Response(200, json=dict(data=dict(jobPosting=row)))) is listed
    assert not probe(url, httpx.Response(200, json=dict(data=dict(jobPosting=None))))
    url = 'https://example.wd1.myworkdayjobs.com/en-US/Jobs/job/Chicago/Engineer_R42'
    for allowed in [True, False]:
        info = dict(title='Engineer', canApply=allowed, isExpired=False)
        assert probe(url, httpx.Response(200, json=dict(jobPostingInfo=info))) is allowed
    assert probe('https://jobs.smartrecruiters.com/example/42-engineer',
                 httpx.Response(200, json=dict(id='42', active=True, visibility='PUBLIC')))
    assert probe('https://apply.workable.com/example/j/ABC123',
                 httpx.Response(200, json=dict(shortcode='ABC123', state='published')))


def test_html_requires_an_individual_open_posting():
    live = httpx.Response(200, text='<h1>Engineer</h1><a>Apply Now</a>')
    assert probe(GREENHOUSE, httpx.Response(502), live)
    assert probe(ICIMS, live)
    assert not probe(ICIMS, httpx.Response(404))
    assert not probe(ICIMS, httpx.Response(302, headers={'location': '/careers'}))
    for text in ['Welcome to our careers page', 'Engineer <script>Apply</script>', 'Please log in',
                 'Apply for Engineer <div>We are no longer <b>accepting</b> applications</div>',
                 'Apply for Engineer - position has been filled.',
                 'Engineer Apply ' + 'x' * 1_000_000]:
        assert not probe(ICIMS, httpx.Response(200, text=text))


@pytest.mark.parametrize('address', ['127.0.0.1', '10.0.0.1', '169.254.169.254', '192.168.1.1', '224.0.0.1'])
def test_employer_address_must_be_public(monkeypatch, address):
    monkeypatch.setattr('socket.gethostbyname', lambda host: address)
    assert not probe('https://careers.example.org/jobs/42')


def test_employer_page_connection_is_pinned(monkeypatch):
    url = 'https://careers.example.org/jobs/42'
    monkeypatch.setattr('socket.gethostbyname', lambda host: '93.184.216.34')

    def page(request):
        assert request.url.host == '93.184.216.34'
        assert request.headers['host'] == request.extensions['sni_hostname'] == 'careers.example.org'
        return httpx.Response(200, text='Engineer <button>Apply</button>')

    job = JobRecord('Example', 'Engineer', 'Chicago', url, None, '', 'freehire_search', 'freehire')
    assert is_live(job, transport=httpx.MockTransport(page))
    assert not probe(url, httpx.Response(502))
    assert not probe(url, httpx.Response(301, headers={'location': '/careers'}))


@pytest.mark.parametrize('status, expected', [(429, None), (404, False), (410, False)])
def test_refresh_distinguishes_throttling_from_closure(status, expected):
    assert probe(GREENHOUSE, httpx.Response(status)) is expected

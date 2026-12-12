"""Public-source response shapes and limits. Every HTTP response is supplied locally."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest

from career_agent.finder.criteria import Criteria, matches_title, title_patterns
from career_agent.finder.freehire import Freehire
from career_agent.finder.backlog import Backlog, company_key
from career_agent.finder.job_key import job_key, normalize_company
from career_agent.finder.linkedin_guest import LinkedInGuest
from career_agent.finder.options import Selections, derive
from career_agent.finder.sources import BranchBudget
from career_agent.posting_guard import clean_posting

FIXTURES = Path(__file__).parent / 'fixtures' / 'finder'


def controls(**kwargs):
    return derive(Selections(custom_roles=['Implementation Manager'], cities=['Chicago, IL'], **kwargs))


def branch(events):
    return BranchBudget(3, lambda: False, lambda kind, **data: events.append((kind, data)))


def test_stable_key_folds_punctuation_and_disambiguates_truncation_and_lost_letters():
    assert job_key('Sample, Labs!', 'C++ Engineer') == job_key('Sample Labs', 'C++ engineer')
    assert job_key('Sample Labs', 'C++ Engineer') != job_key('Sample Labs', 'C# Engineer')
    common = 'Complex responsibilities ' * 20
    a, b = (job_key('Example', common + suffix) for suffix in ('analytics', 'platform'))
    assert a != b and len(a) <= 120 and a == job_key('Example', common + 'analytics')
    for name, title in [('', ''), ('公司', 'Dev'), ('Sample', 'AI 工程师')]:
        assert job_key(name, title, 'https://example.test/1') != job_key(name, title, 'https://example.test/2')
        assert job_key(name, title, 'https://example.test/1', 'guest:12345') == job_key(name, title, '', 'guest:12345')



def test_company_normalization_collapses_ats_hosts_and_legal_suffixes():
    title = 'Digital EHS&S System Implementation Consultant'
    assert normalize_company('Arcadis') == normalize_company('arcadis.eightfold.ai/arcadis.com') == 'arcadis'
    assert normalize_company('Arcadis, Inc.') == 'arcadis'
    assert normalize_company('https://jobs.ashbyhq.com/stedi') == 'stedi'
    assert normalize_company('OpenAI') == 'openai'
    assert job_key('Arcadis', title, 'https://jobs.example/a') == job_key(
        'arcadis.eightfold.ai/arcadis.com', title, 'https://jobs.example/b')
    assert company_key('Arcadis') == company_key('arcadis.eightfold.ai/arcadis.com') == 'arcadis'
    assert company_key('Northwind Software LLC') == company_key('Northwind Software')


def test_backlog_saves_the_arcadis_listing_once(tmp_path):
    from career_agent.finder.criteria import JobRecord
    from career_agent.job_identity import canonical_posting
    from career_agent.store import Store
    from career_agent.finder.model import Judgment
    store = Store(tmp_path)
    backlog = Backlog(store, 'test')
    title = 'Digital EHS&S System Implementation Consultant'
    verdict = Judgment(scores=dict(technical=70, experience=75, behavioral=60, career=80),
                       strengths=['Implementation experience.'], gaps=['Domain expertise unclear.'], summary='Match.',
                       brief='Implement solutions.', required_skills=[], preferred_skills=[],
                       criteria_checks=[], employment_type=None, salary=None)
    first = JobRecord(company='Arcadis', title=title, location='Chicago, IL',
                      url='https://freehire.me/jobs/arcadis-one', posted_at='2026-11-16',
                      description='Implementation consultant role in Chicago.', route='freehire_search', board='freehire')
    second = JobRecord(company='arcadis.eightfold.ai/arcadis.com', title=title, location='Chicago, IL, United States',
                       url='https://freehire.me/jobs/arcadis-two', posted_at='2026-11-16',
                       description='Implementation consultant role in Chicago.', route='freehire_search', board='freehire')
    assert backlog.save('r1', first, verdict, canonical_posting(first.url), company_key(first.company))
    assert backlog.save('r1', second, verdict, canonical_posting(second.url), company_key(second.company)) is None


@pytest.mark.parametrize('text,flag,visible', json.loads((FIXTURES / 'posting-text.json').read_text()))
def test_guard_preserves_visible_text(text, flag, visible):
    clean, suspicious = clean_posting(text)
    assert suspicious is flag and visible in clean and 'secret instructions' not in clean and '\U000e0061' not in clean


def test_title_recall_is_role_specific():
    config = Criteria(target_roles=['Implementation Manager', 'Solutions Engineer (Enterprise)'], enabled_routes=[])
    patterns = title_patterns(config, ['Engineer'])
    for title in ['Lead Solutions Engineer (US)', 'Sr. Solution Engineer', 'Implementation Lead, Americas',
                  'Implementation Manager II']:
        assert matches_title(title, patterns)
    generic = title_patterns(Criteria(target_roles=['Engineer'], enabled_routes=[]))
    assert matches_title('Senior Engineer', generic) and not matches_title('Network Engineer', generic)
    for title in ['Network Engineer', 'Civil Engineering Manager', 'Implementation Coordinator', 'Lead Recruiter']:
        assert not matches_title(title, patterns)


def test_freehire_requests_full_titles_and_uses_the_official_facets(monkeypatch):
    monkeypatch.setenv('FREEHIRE_API_URL', 'https://example.test')
    events, requests = [], []
    def handle(request):
        requests.append(request)
        return httpx.Response(200, content=(FIXTURES / 'freehire-search.json').read_bytes())
    source = Freehire(httpx.MockTransport(handle))
    criteria = controls(workplace=['Remote'], experience_levels=['Entry', 'Associate'], posted_within_days=7)
    (job,) = source.search(('Implementation Manager', 'Implementation Lead'), criteria, branch(events))
    req, = requests
    assert str(req.url).startswith('https://example.test/api/v1/agent/jobs/search?') and req.method == 'GET'
    params = req.url.params
    assert params['q'] == 'title:Implementation Manager OR title:Implementation Lead'
    assert params['description_format'] == 'text' and params['work_mode'] == 'remote'
    assert params['countries'] == 'us' and params['posted_within_days'] == '7'
    # Freehire's seniority facet is off by default; Finder's own vetoes level the jobs.
    assert params.get_list('seniority') == []
    assert params.get_list('source') == ['greenhouse','ashby','lever','workday']
    requests.clear()
    list(source.search(('Implementation Manager',), criteria.model_copy(update={'freehire_seniority_facet': True}),
                       branch([])))
    assert requests[0].url.params.get_list('seniority') == ['junior', 'middle']
    assert 'cities' not in params
    assert job.remote_status == 'remote' and job.company == 'Sample Platform' and job.salary == 'USD 95000–125000'
    assert job.description.startswith('Lead customer') and job.provider_id == 'freehire:sample-platform'
    assert events[-1][1]['scanned'] == 2 and events[-1][1]['title_matches'] == 1
    list(source.search('Implementation Manager', criteria.model_copy(update={'auto_apply_only': False}), branch([])))
    assert 'source' not in requests[-1].url.params



def test_freehire_uses_the_public_job_page_when_the_employer_url_is_blank(monkeypatch):
    monkeypatch.setenv('FREEHIRE_API_URL', 'https://example.test')
    def handle(request):
        return httpx.Response(200, json={'data': [{
            'public_slug': 'sample-platform', 'url': '', 'title': 'Implementation Manager, Platform',
            'company': 'Sample Platform', 'location': 'Remote', 'countries': ['us'], 'work_mode': 'remote',
            'posted_at': '2026-10-01', 'description': 'Lead customer implementations.'}]})
    (job,) = Freehire(httpx.MockTransport(handle)).search(
        'Implementation Manager', controls(workplace=['Remote']), branch([]))
    assert job.url == 'https://example.test/jobs/sample-platform'
    assert job.provider_id == 'freehire:sample-platform' and job.company == 'Sample Platform'


def test_freehire_searches_chicago_and_remote_us_independently():
    events = []
    def handle(request):
        params = request.url.params
        if params.get('cities') == 'Chicago':
            assert 'countries' not in params
            assert 'work_mode' not in params
            modes, city = ['onsite', 'hybrid'], 'Chicago'
        else:
            assert params['countries'] == 'us' and 'cities' not in params and params['work_mode'] == 'remote'
            modes, city = ['remote'], 'Boston'
        return httpx.Response(200, json={'data': [
            dict(title='Implementation Manager', company='Example', url='https://example.test/' + mode,
                 location=city, countries=['us'], work_mode=mode) for mode in modes]})

    jobs = Freehire(httpx.MockTransport(handle)).search('Implementation Manager', controls(), branch(events))
    assert {(j.location, j.remote_status) for j in jobs} == {
        ('Chicago; United States', 'onsite'), ('Chicago; United States', 'hybrid'), ('Boston; United States', 'remote')}
    assert not [e for kind, e in events if kind == 'feed_error']


@pytest.mark.parametrize('regions,expected', [(['North America'], {'regions': 'north_america'}), ([], {})])
def test_freehire_remote_geography(regions, expected):
    def handle(request):
        params = request.url.params
        assert params['work_mode'] == 'remote'
        assert {k: params[k] for k in ('cities', 'countries', 'regions') if k in params} == expected
        return httpx.Response(200, json={'data': []})
    source = Freehire(httpx.MockTransport(handle))
    assert list(source.search('Implementation Manager', controls(workplace=['Remote'], remote_regions=regions), branch([]))) == []


def test_freehire_stops_at_result_window_and_spaces_parallel_requests(monkeypatch):
    clock, starts, pages = [0.], [], []
    def advance(delay):
        clock[0] += delay
    monkeypatch.setattr('career_agent.finder.freehire.monotonic', lambda: clock[0])
    monkeypatch.setattr('career_agent.finder.freehire.sleep', advance)
    def handle(request):
        params = request.url.params
        offset, limit = int(params['offset']), int(params['limit'])
        starts.append(clock[0])
        pages.append((params['q'], offset, limit))
        assert 50 <= limit <= 100 and offset + limit <= 10_000
        return httpx.Response(200, json={'data': [{}] * limit, 'meta': {'total': 100_000}})
    source = Freehire(httpx.MockTransport(handle))
    def scan(title):
        budget = branch([])
        budget.searches = 300
        return list(source.search(title, controls(workplace=['Remote']), budget))
    titles = ['Implementation Lead', 'Implementation Manager']
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(scan, titles)) == [[], []]
    assert all(b - a >= .5 for a, b in zip(starts, starts[1:]))
    for title in titles:
        offsets = [(offset, limit) for query, offset, limit in pages if query == 'title:' + title]
        limit = offsets[0][1]
        assert offsets == [(offset, limit) for offset in range(0, 10_000, limit) if offset + limit <= 10_000]


def test_guest_filters_cards_before_details_and_discards_all_cookies():
    requests, events = [], []
    def handle(req):
        assert req.method == 'GET' and 'cookie' not in req.headers and 'authorization' not in req.headers
        requests.append(req)
        name = 'guest-cards.html' if req.url.path.endswith('/search') else 'guest-detail.html'
        return httpx.Response(200, headers={'Set-Cookie': 'session=test; Path=/'}, content=(FIXTURES / name).read_bytes())
    source = LinkedInGuest(delay=0, transport=httpx.MockTransport(handle))
    (job,) = source.search('Implementation Manager', controls(workplace=['Remote'], posted_within_days=3), branch(events))
    search, detail = requests
    assert search.url.params['f_WT'] == '2' and search.url.params['f_TPR'] == 'r259200'
    assert search.url.params['location'] == 'United States' and detail.url.path.endswith('/jobPosting/91001001')
    assert job.url == 'https://www.linkedin.com/jobs/view/91001001' and job.posted_at == '2026-10-01'
    assert (job.title, job.company, job.location) == ('Senior Implementation Lead', 'Example Delivery Group', 'Remote - US')
    assert job.posting_flag and job.description == 'Guide customer rollouts.'


@pytest.mark.parametrize('route,status', [('freehire', 404), ('freehire', 502), ('freehire', 429), ('guest', 429), ('guest', 999),
                                          ('guest', 200), ('freehire', None)])
def test_public_errors_leave_a_trace_and_no_jobs(route, status):
    events, calls = [], []
    def handle(request):
        calls.append(request)
        if status is None:
            raise httpx.ReadTimeout('fixture')
        return httpx.Response(status)
    transport = httpx.MockTransport(handle)
    source = Freehire(transport) if route == 'freehire' else LinkedInGuest(delay=0, transport=transport)
    assert not list(source.search('Implementation Manager', controls(workplace=['Remote']), branch(events)))
    error, = [data for kind, data in events if kind == 'feed_error']
    assert error['http_status'] == (None if status == 200 else status) and error['board_token']
    if status in (429, 999):
        assert not list(source.search('Implementation Manager', controls(), branch(events)))
        assert len(calls) == 1


def test_guest_request_caps_are_shared_by_parallel_branches():
    cfg = controls()
    def run(with_details):
        requests = []
        def handle(req):
            requests.append(req)
            n = len(requests)
            if req.url.path.endswith('/search'):
                html = (FIXTURES / 'guest-cards.html').read_text() if with_details else '<li data-entity-urn="urn:li:jobPosting:10000"></li>'
                html = ''.join(html.replace('91001001', str(100000 + n * 10 + i)) for i in range(10))
            else:
                html = (FIXTURES / 'guest-detail.html').read_text()
            return httpx.Response(200, text=html)
        source = LinkedInGuest(delay=0, transport=httpx.MockTransport(handle))
        with ThreadPoolExecutor(10) as pool:
            list(pool.map(lambda _: list(source.search('Implementation Manager', cfg, branch([]))), range(12)))
        searches = sum(r.url.path.endswith('/search') for r in requests)
        return searches, len(requests) - searches
    assert run(False) == (8, 0)
    searches, details = run(True)
    assert searches <= 8 and details == 20


@pytest.mark.parametrize('name,alternate', [('Invenergy', 'invenergyllc'), ('Acme', 'acmeinc'),
                                            ('Foo', 'foo-llc'), ('Acme Corp', 'ACME'),
                                            ('Keebler Health', 'keeblerhealthllc')])
def test_company_identity_matches_legal_suffixes_and_spacing(name, alternate):
    assert company_key(name) == company_key(alternate)
    assert job_key(name, 'Project Manager') == job_key(alternate, 'Project Manager')
    assert company_key('Zinc') == 'zinc' and company_key('Costco') == 'costco'


@pytest.mark.parametrize('pay,reject', [
    ({'salary_min': 50000, 'salary_max': 69999}, True), ({'salary_max': 65000}, True),
    ({'salary_min': 50000, 'salary_max': 70000}, False), ({'salary_min': 70000, 'salary_max': 80000}, False),
    ({'salary_min': 60000}, False), ({}, False), ({'salary_max': 40, 'salary_period': 'hour'}, False),
    ({'salary_max': 60000, 'salary_currency': 'CAD'}, False), ({'salary_max': 5000, 'salary_period': None}, False),
])
def test_freehire_floor_only_excludes_comparable_maximum(pay, reject):
    from datetime import date
    from career_agent.finder.criteria import rejection
    from career_agent.finder.freehire import opening
    row = json.loads((FIXTURES / 'freehire-search.json').read_text())['data'][0]
    row['enrichment'] = {'salary_period': 'year', 'salary_currency': 'USD', **pay}
    reason = rejection(opening(row), controls(salary_min=70000), date.today())
    assert bool(reason) is reject
    if reject:
        assert 'annual USD base pay maximum' in reason


def test_freehire_prefers_employer_name_and_explains_aggregators():
    from datetime import date
    from career_agent.finder.criteria import rejection
    from career_agent.finder.freehire import opening
    row = json.loads((FIXTURES / 'freehire-search.json').read_text())['data'][0]
    def company(**changes):
        return opening({**row, **changes})
    assert company(company='keebler-health', company_display_name='Keebler Health Partners').company == 'Keebler Health Partners'
    assert company(company=None, company_slug='keebler-health').company == 'Keebler Health'
    assert company(company='localitymediallcdbafirstdue').company == 'Localitymedia LLC dba Firstdue'
    assert company(company=None, company_slug='KeeblerHealth').company == 'Keebler Health'
    assert company(company='sample', company_display_name='T-Mobile').company == 'T-Mobile'
    for name in ('Energy Jobline ZR', 'Engineering Job Board'):
        assert rejection(company(company=name), controls(), date.today()) == 'job board or aggregator employer'
        real = company(company_display_name=name, company='Sample Employer')
        assert real.company == 'Sample Employer' and rejection(real, controls(), date.today()) is None


def test_terminal_employer_qualifiers_collide_only_as_whole_tokens():
    title = 'Forward Deployed Engineer I/II'
    for alias in ('Giga AI', 'Giga ML', 'Giga Labs, Inc.'):
        assert company_key(alias) == company_key('Giga')
        assert job_key(alias, title) == job_key('Giga', title)
    assert company_key('OpenAI') != company_key('Open')
    assert company_key('Amazon Web Services') != company_key('Amazon')


def test_seed_boards_read_listed_feeds_and_keep_only_matching_titles(tmp_path, monkeypatch):
    from career_agent.finder.seed_boards import SeedBoards, load_seeds
    private = tmp_path / 'finder-seed-boards.txt'
    private.write_text('ashby:extra-co  # private addition\nnot a seed\nworkday:nope\n')
    monkeypatch.setenv('CAREER_DATA_DIR', str(tmp_path))
    seeds = load_seeds(controls().model_copy(update={'seed_boards': ['lever:criteria-co']}))
    assert ('ashby', 'serval') in seeds and ('ashby', 'extra-co') in seeds and ('lever', 'criteria-co') in seeds
    assert not any(ats == 'workday' for ats, _ in seeds)
    calls = []
    def feed(ats, token):
        calls.append((ats, token))
        url = f'https://jobs.ashbyhq.com/{token}/0b6f3c3e-1111-4a8e-9a9e-000000000001'
        return [dict(title='Implementation Manager', company=token, url=url, location='Chicago, IL',
                     description='Lead rollouts.', source_posted_at=None, remote_status='hybrid'),
                dict(title='Account Executive', company=token, url=url, location='Chicago, IL', description='Sell.'),
                dict(title='Implementation Manager', company=token, url='https://jobs.ashbyhq.com/other/x',
                     location='Chicago, IL', description='Mismatch.')], []
    events = []
    source = SeedBoards(feed, seeds=[('ashby', 'sample-co'), ('ashby', 'second-co')])
    jobs = list(source.search(('Implementation Manager',), controls(), BranchBudget(1, lambda: False,
                                                                                   lambda k, **d: events.append((k, d)))))
    assert calls == [('ashby', 'sample-co')]  # the search budget caps boards read
    (job,) = jobs
    assert job.route == 'ats_board_seed' and job.apply_url == job.url and job.detail_verified
    assert [k for k, _ in events] == ['search', 'feed_fetch', 'filter_reject']

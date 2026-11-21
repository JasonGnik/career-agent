"""Public board discovery uses synthetic employers and offline feeds."""
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from career_agent import employer_boards as boards
from career_agent import sources
from career_agent.harness import execute
from career_agent.job_identity import canonical_posting
from career_agent.live_eval.boards import BoardIndex, DEFAULT_TARGETS
from career_agent.models import Preferences
from career_agent.store import Store
from support import BatchProvider, read_test_pages

UUID = '4d6327b7-b367-4a42-9741-63c91989fdc3'
LEVER = 'https://jobs.lever.co/Acme/abc'
SMART = 'https://jobs.smartrecruiters.com/Acme/743999123-engineer'
BODY = ('Responsibilities include working with customers to understand their deployment requirements. '
        'Coordinate implementation projects and explain product integrations to customers and colleagues.')


@pytest.mark.parametrize('url,expected', [
    ('https://boards.greenhouse.io/Acme/jobs/19?gh_src=index', ('greenhouse', 'acme', False)),
    ('https://job-boards.eu.greenhouse.io/Acme/jobs/19/', ('greenhouse', 'acme', True)),
    (LEVER + '/apply?source=test', ('lever', 'acme', False)),
    (LEVER.replace('jobs.', 'jobs.eu.'), ('lever', 'acme', True)),
    (f'https://jobs.ashbyhq.com/Acme/{UUID}/application', ('ashby', 'acme', False)),
    (SMART + '?utm_source=test', ('smartrecruiters', 'acme', False)),
    (f'https://jobs.smartrecruiters.com/Acme/{UUID}', ('smartrecruiters', 'acme', False)),
])
def test_posting_board(url, expected):
    assert boards.posting_board(url).key == expected


@pytest.mark.parametrize('url', [
    'https://jobs.lever.co/Acme', 'https://jobs.ashbyhq.com/Acme/jobs',
    'https://careers.example/jobs?gh_jid=123', 'https://boards.greenhouse.io/acme/jobs',
    'https://jobs.lever.co.evil.example/Acme/abc', 'https://jobs.lever.co/%2f/abc',
    'https://jobs.smartrecruiters.com/Acme', 'https://jobs.smartrecruiters.com/Acme/search',
    'https://jobs.smartrecruiters.com/Acme/123/path', 'http://jobs.lever.co/Acme/abc',
    'https://user@jobs.lever.co/Acme/abc', 'https://jobs.lever.co:444/Acme/abc',
    'https://www.linkedin.com/jobs/view/123456', None,
])
def test_non_posting_or_unsafe_url_cannot_seed_board(url):
    assert boards.posting_board(url) is None


def test_defaults_and_forward_deployed_title_match():
    expected = {'implementation consultant', 'implementation manager', 'solutions consultant',
                'technical account manager', 'customer success engineer', 'ai deployment strategist',
                'associate product manager', 'forward deployed engineer (early career / new grad)',
                'solutions engineer', 'ai solutions engineer'}
    assert expected <= {r.casefold() for r in DEFAULT_TARGETS['roles']}
    assert expected == set(Preferences().target_roles.casefold().split(', '))
    assert boards.matches({'title': 'New Grad Forward-Deployed Software Engineer', 'location': 'Chicago'},
                          DEFAULT_TARGETS)


def test_scoped_persistence_first_source_and_rotation(tmp_path):
    store = Store(tmp_path)
    boards.remember_boards(store, 'one', [LEVER + '?ref=search', SMART])
    original = boards.discovered_boards(store, 'one')
    assert original[0]['source_posting'] == LEVER and original[0]['first_seen']
    reopened = Store(tmp_path)
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda _: boards.remember_boards(reopened, 'one', [LEVER.lower() + '2']), range(4)))
    assert boards.discovered_boards(reopened, 'one') == original
    assert boards.discovered_boards(reopened, 'two') == []
    targets = {'max_boards_per_run': 1}
    [(board, origin)] = boards.board_plan(reopened, 'one', targets)
    assert board.key == ('lever', 'acme', False) and origin == 'discovered'
    boards.mark_scanned(reopened, 'one', board)
    assert boards.board_plan(reopened, 'one', targets)[0][0].ats == 'smartrecruiters'
    assert boards.board_plan(reopened, 'one', targets, ['jobs.lever.co']) == [(board, origin)]
    assert boards.board_plan(reopened, 'one', targets, ['linkedin.com']) == []
    plan = boards.board_plan(reopened, 'one', {'boards': {'lever': ['ACME', 'acme']}})
    assert [(b.key, origin) for b, origin in plan] == [
        (('smartrecruiters', 'acme', False), 'discovered'), (board.key, 'configured')]
    assert boards.board_plan(reopened, 'one', {'boards': {'lever': ['ACME']}, 'max_boards_per_run': 1}) == plan[:1]


def smart_row(id, **overrides):
    return dict({'id': id, 'name': 'Solutions Engineer', 'company': {'identifier': 'Acme', 'name': 'Acme Co'},
                'location': {'city': 'Chicago', 'region': 'IL', 'country': 'us', 'remote': True},
                'releasedDate': '2026-11-01'}, **overrides)


def test_smart_feed_pagination_identity_details_and_page_bound(monkeypatch):
    calls = []
    endpoint = 'https://api.smartrecruiters.com/v1/companies/Acme/postings'
    def feed(url, *, params=None):
        calls.append((url, params))
        if params is None:
            assert url == endpoint + '/743999123'
            return smart_row('743999123', jobAd={'sections': {'jobDescription': {'text': '<p>Build integrations.</p>'}}})
        assert url == endpoint and params['destination'] == 'PUBLIC' and params['limit'] == 2
        # Some pages duplicate an ad. Cross-tenant rows do not belong to this board.
        rows = {0: [smart_row('743999123', postingUrl=SMART), smart_row('2')],
                2: [smart_row('2'), smart_row('3', company={'identifier': 'Other'})]}
        return {'offset': params['offset'], 'totalFound': 30, 'content': rows[params['offset']]}
    monkeypatch.setattr(sources, 'public_feed', feed)
    monkeypatch.setattr(boards, 'SMART_PAGE_SIZE', 2)
    monkeypatch.setattr(boards, 'SMART_MAX_PAGES', 2)
    jobs, errors = boards.read_board('smartrecruiters', 'Acme')
    assert [c[1]['offset'] for c in calls] == [0, 2] and 'partial' in errors[0]['reason']
    assert len(jobs) == 2
    job = jobs[0]
    assert job['url'] == SMART and job['id'] == canonical_posting(SMART.split('-engineer')[0])
    assert (job['title'], job['company'], job['location']) == ('Solutions Engineer', 'Acme Co', 'Chicago, IL, us')
    assert job['remote_status'] == 'remote' and job['availability'] == 'listed_at_source'
    details = boards.SmartDetails()
    details.populate(job)
    assert job['description'] == 'Build integrations.' and job['detail_status'] == 'read'
    details.populate({**job, 'description': ''})
    assert len(calls) == 3


def test_smart_feed_stops_at_total_and_retains_prior_page_on_failure(monkeypatch):
    fail = False
    def feed(url, *, params):
        offset = params['offset']
        assert offset < 2
        if fail and offset:
            raise httpx.ReadTimeout('timed out')
        return {'offset': offset, 'totalFound': 2, 'content': [smart_row(str(offset + 1))]}
    monkeypatch.setattr(sources, 'public_feed', feed)
    jobs, errors = boards.read_board('smartrecruiters', 'Acme')
    assert len(jobs) == 2 and not errors
    fail = True
    jobs, errors = boards.read_board('smartrecruiters', 'Acme')
    assert len(jobs) == 1 and errors[0]['board'] == 'Acme'


def test_verification_bound_includes_new_tavily_boards_and_respects_region(monkeypatch):
    calls = []
    eu = LEVER.replace('jobs.', 'jobs.eu.')
    def feed(url, **kwargs):
        calls.append(url)
        assert url == 'https://api.eu.lever.co/v0/postings/Acme?mode=json'
        return [{'text': 'Engineer', 'hostedUrl': u} for u in (eu, LEVER)]
    monkeypatch.setattr(sources, 'public_feed', feed)
    index = BoardIndex(limit=1)
    assert index.verify({'url': eu})[0]['url'] == eu
    assert index.verify({'url': eu + '/apply'})[0]['url'] == eu
    assert len(index.get('lever', 'acme', eu=True)) == 1
    assert index.verify({'url': LEVER}) == (None, 'Board read limit reached')
    assert len(calls) == 1
    assert BoardIndex(limit=0).verify({'url': SMART}) == (None, 'Board read limit reached')


def test_opportunity_learns_other_source_then_finds_new_matching_board_job(tmp_path, monkeypatch):
    scope = 'candidate'
    store = Store(tmp_path)
    store.put(scope, 'settings', 'preferences',
              Preferences(target_roles='solutions engineer', location='Chicago', max_boards_per_run=1).model_dump())

    def run(loader, reader):
        store.enqueue(scope, {'mode': 'anthropic', 'source': 'web', 'max_results': 1})
        run = store.claim()
        execute(store, run, BatchProvider(), source_loader=loader, page_reader=reader)
        return store.runs(scope)[0]

    job = dict(id='lead-1', url=LEVER, title='Solutions Engineer', company='Acme', location='Chicago',
               content=BODY, source='public_index')
    result = run(lambda *args: ([job], []), read_test_pages)
    assert result['status'] == 'completed'
    [board] = boards.discovered_boards(store, scope)
    assert board['source_posting'] == LEVER

    def feed(url, **kw):
        assert url == 'https://api.lever.co/v0/postings/Acme?mode=json'
        return [dict(text=role, hostedUrl=LEVER + id, categories={'location': city}, descriptionPlain=BODY)
                for role, id, city in [('Nurse', '1', 'Chicago'), ('Solutions Engineer', '2', 'Boston'),
                                       ('Solutions Engineer', '3', 'Chicago')]]
    monkeypatch.setattr(sources, 'public_feed', feed)
    result = run(lambda *a: pytest.fail('Board already supplied the requested batch'),
                 lambda *a: pytest.fail('Employer supplied the posting body'))
    assert result['status'] == 'completed'
    [job] = result['jobs']
    assert job['url'] == LEVER + '3' and job['source'] == 'lever'

import httpx
import pytest

from career_agent.finder import public_boards
from career_agent.finder.criteria import Criteria
from career_agent.finder.sources import BranchBudget


@pytest.fixture(autouse=True)
def no_delay(monkeypatch):
    monkeypatch.setattr(public_boards, 'sleep', lambda _: None)


def search(seeds, handler, *, automatic=False):
    source = public_boards.PublicBoards(seeds=seeds, transport=httpx.MockTransport(handler))
    criteria = Criteria(auto_apply_only=automatic, enabled_routes=[source.route])
    budget = BranchBudget(10, lambda: False, lambda *args, **kwargs: None)
    return list(source.search(('Sales Engineer',), criteria, budget))


def test_only_matching_active_public_titles_survive():
    calls = []
    listing = dict(name='Sales Engineer', company={'name': 'Acme', 'identifier': 'Acme'},
                   location={'city': 'Chicago', 'region': 'IL', 'country': 'us', 'hybrid': True},
                   visibility='PUBLIC', releasedDate='2026-05-21T12:00:00Z')
    rows = [dict(listing, id='1', name='Accountant'), dict(listing, id='2', visibility='INTERNAL'),
            dict(listing, id='3'), dict(listing, id='4'), dict(listing, id='5'),
            dict(listing, id='6', company={'identifier': 'Other'})]

    def handler(request):
        calls.append(request.url.path.split('/')[-1])
        if calls[-1] == 'postings':
            return httpx.Response(200, json={'content': rows})
        detail = dict(rows[int(calls[-1]) - 1], id='8' if calls[-1] == '4' else calls[-1], active=calls[-1] != '3',
                      compensation=dict(currency='USD', min=80000, max=105000, period='YEARLY'),
                      jobAd={'sections': {'requirements': {'text': 'Two years of experience.'}}})
        return httpx.Response(200, json=detail)

    job, = search([('smartrecruiters', 'Acme')], handler)
    assert calls == ['postings', '3', '4', '5']
    assert job.url == 'https://jobs.smartrecruiters.com/Acme/5'
    assert job.description == 'Two years of experience.'
    assert job.salary == 'USD 80000–105000 YEARLY'
    assert job.posted_at == listing['releasedDate']
    assert job.remote_status == 'hybrid'


def test_workable_published_dates_locations_and_safe_links():
    row = dict(shortcode='AB12345678', title='Sales Engineer', state='Illinois', published_on='2026-02-12',
               url='https://apply.workable.com/j/AB12345678', description='Build demos.',
               requirements='Know SQL.', locations=[{'city': 'Chicago', 'region': 'Illinois'}])
    body = {'name': 'Acme', 'jobs': [row, dict(row, state='California', locations=[{'city': 'Oakland', 'region': 'California'}]),
                                    dict(row, state='inactive', locations=[{'city': 'Boston'}]),
                                    dict(row, url='https://example.test/j/AB12345678')]}
    job, = search([('workable', 'acme')], lambda _: httpx.Response(200, json=body))
    assert job.location == 'Chicago, Illinois; Oakland, California'
    assert 'Know SQL.' in job.description
    assert job.posted_at == row['published_on']
    assert job.url == row['url']


def test_seeds_auto_apply_and_rate_limit(tmp_path):
    path = tmp_path / 'boards.txt'
    path.write_text('workable:a\nworkable:a # duplicate\nworkable:../bad\nworkable:b\nsmartrecruiters:c\n')
    seeds = public_boards.load_seeds(path)
    assert seeds == [('workable', 'a'), ('workable', 'b'), ('smartrecruiters', 'c')]
    calls = []

    def limited(request):
        calls.append(request.url.host)
        return httpx.Response(429, headers={'Retry-After': '60'})

    assert not search(seeds, limited, automatic=True)
    assert not calls
    assert not search(seeds, limited)
    assert calls == ['apply.workable.com', 'api.smartrecruiters.com']

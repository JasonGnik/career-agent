"""Synthetic public payloads only."""
import httpx

from career_agent.finder import public_boards
from career_agent.finder.criteria import Criteria
from career_agent.finder.freehire import opening
from career_agent.finder.sources import BranchBudget
from career_agent.finder.seed_boards import SeedBoards


def freehire(**fields):
    return opening(dict(company='Example', title='Analyst', public_slug='example-analyst', **fields))


def test_freehire_native_fields_win():
    job = freehire(experience_level=' Associate ', employment_type='Full-time',
                   skills=[' SQL ', 'C++', None, 'SQL', ''], work_mode='on_site', remote=True,
                   posted_at='2026-01-01', cities=['Toronto'], countries=['ca'],
                   salary=dict(min=70000, currency='CAD', period='year'),
                   enrichment=dict(seniority='senior', employment_type='internship',
                                   experience_years_min=0, salary_max=120000))
    assert job.employment_type == 'Full-time'
    assert job.site_seniority == 'Associate'
    assert job.skills == ('SQL', 'C++')
    assert job.experience_years_min == 0
    assert job.remote_status == 'onsite'
    assert job.location == 'Toronto; Canada'
    assert job.posted_at == '2026-01-01'
    assert job.salary == 'CAD from 70000 year'


def test_freehire_enrichment_is_not_a_site_label():
    job = freehire(remote=True, updated_at='2026-02-01', enrichment=dict(
        seniority='senior', employment_type='internship', skills=['SQL'], experience_years_min=4,
        salary_max=90000, salary_currency='USD', salary_period='year'))
    assert job.site_seniority == '' and job.skills == ()
    assert job.employment_type is None
    assert job.remote_status == 'remote' and job.posted_at is None
    assert job.experience_years_min == 4
    assert job.salary == 'USD up to 90000 year'


def test_bad_optional_fields_keep_identity():
    job = freehire(experience_level={}, skills='SQL', work_mode='unspecified', remote=False,
                   cities=[None, 'Paris'], countries='fr', posted_at=[], employment_type=['intern'],
                   enrichment={'experience_years_min': True})
    assert job.location == 'Paris' and job.remote_status == 'unknown'
    assert job.site_seniority == '' and job.skills == ()
    assert job.experience_years_min is job.employment_type is job.posted_at is None


def board_job(monkeypatch, ats, page, detail=None):
    monkeypatch.setattr(public_boards, 'sleep', lambda _: None)

    def handler(request):
        body = detail if request.url.path.endswith('/123') else page
        return httpx.Response(200, json=body)

    jobs, errors = public_boards.read_board(ats, 'example', transport=httpx.MockTransport(handler))
    assert not errors
    job, = jobs
    return job


def test_workable_visible_locations_and_workplace(monkeypatch):
    row = dict(title='Analyst', shortcode='ABCDE', url='https://apply.workable.com/j/ABCDE',
               experience='Entry level', employment_type='Part-time', published_on='2026-01-02',
               telecommuting=True, locations=[dict(city='Hidden', hidden=True),
                                             dict(city='Paris', country='France', workplace_type='hybrid')],
               salary=dict(salary_from=40000, salary_to=50000, salary_currency='EUR'))
    job = board_job(monkeypatch, 'workable', dict(name='Example', jobs=[row]))
    assert job.remote_status == 'hybrid' and job.location == 'Paris, France'
    assert job.site_seniority == 'Entry level' and job.employment_type == 'Part-time'
    assert job.salary == 'EUR 40000–50000' and job.posted_at == '2026-01-02'


def test_smart_detail_preserves_listing_only_fields(monkeypatch):
    row = dict(name='Analyst', id='123', visibility='PUBLIC', company=dict(identifier='example'),
               location=dict(city='Boston', country='US', remote=True),
               releasedDate='2026-01-03', experienceLevel=dict(label='Director'),
               typeOfEmployment=dict(label='Full-time'))
    detail = dict(name='Analyst', id='123', visibility='PUBLIC', company=row['company'], active=True,
                  experienceLevel=dict(label='Associate'), location=dict(hybrid=True),
                  compensation=dict(currency='USD', max=85000, period='YEARLY'))
    job = board_job(monkeypatch, 'smartrecruiters', dict(content=[row]), detail)
    assert job.site_seniority == 'Associate' and job.employment_type == 'Full-time'
    assert job.remote_status == 'hybrid' and job.location == 'Boston, US'
    assert job.posted_at == '2026-01-03' and job.salary == 'USD up to 85000 YEARLY'


def test_board_source_preserves_normalized_fields():
    url = 'https://jobs.ashbyhq.com/example/12345678-1234-4234-8234-123456789abc'
    row = dict(company='Example', title='Analyst', location='London', url=url, description='Analyze.',
               source_posted_at='2026-01-04', remote_status='on-site', employment_type='FullTime',
               salary='GBP 50000', site_seniority='Junior', skills=['SQL'], experience_years_min=1)
    source = SeedBoards(lambda *a: ([row], []), [('ashby', 'example')])
    budget = BranchBudget(1, lambda: False, lambda *a, **kw: None)
    job, = source.search('Analyst', Criteria(enabled_routes=[source.route]), budget)
    assert job.site_seniority == 'Junior' and job.skills == ('SQL',)
    assert job.experience_years_min == 1 and job.remote_status == 'onsite'
    assert job.employment_type == 'FullTime' and job.salary == 'GBP 50000'
    assert job.posted_at == '2026-01-04' and job.location == 'London'


def test_workable_multiple_sites_and_mixed_modes(monkeypatch):
    row = dict(title='Analyst', shortcode='ABCDE', url='https://apply.workable.com/j/ABCDE',
               locations=[dict(city='Boston', state_code='MA', country_name='United States', workplace_type='on_site'),
                          dict(city='Toronto', country_code='CA', workplace_type='remote')],
               keywords=['internship'], updated_at='2026-01-01')
    job = board_job(monkeypatch, 'workable', dict(name='Example', jobs=[row]))
    assert job.location == 'Boston, MA, United States; Toronto, CA'
    assert job.remote_status == 'unknown'
    assert job.skills == () and job.site_seniority == '' and job.posted_at is None


def test_workable_single_location(monkeypatch):
    row = dict(title='Analyst', shortcode='ABCDE', url='https://apply.workable.com/j/ABCDE',
               location=dict(city='Dublin', country='Ireland', workplace_type='on_site'))
    job = board_job(monkeypatch, 'workable', dict(name='Example', jobs=[row]))
    assert job.location == 'Dublin, Ireland' and job.remote_status == 'onsite'


def test_smart_listing_level_without_detail_level(monkeypatch):
    row = dict(name='Analyst', id='123', visibility='PUBLIC', company=dict(identifier='example'),
               location=dict(city='Madrid', typeOfRemote='ON_SITE'), experienceLevel=dict(label='Mid-Senior Level'))
    detail = dict(name='Analyst', id='123', visibility='PUBLIC', company=row['company'], active=True)
    job = board_job(monkeypatch, 'smartrecruiters', dict(content=[row]), detail)
    assert job.site_seniority == 'Mid-Senior Level'
    assert job.remote_status == 'onsite' and job.location == 'Madrid'

import pytest

from career_agent.recruiter_identity import identity, posting_company, posting_identity, proof


@pytest.mark.parametrize('url,provider', [
    ('northwind.wd504.myworkdayjobs.com/en-US/External/job/City/Engineer_R1', 'workday'),
    ('northwind.myworkdayjobs.com/jobs/job/R1', 'workday'),
    ('wd3.myworkdaysite.com/recruiting/northwind/Careers/job/R1', 'workday'),
    ('job-boards.greenhouse.io/Northwind/jobs/123', 'greenhouse'),
    ('boards.eu.greenhouse.io/embed/job_app?for=northwind&token=123', 'greenhouse'),
    ('jobs.ashbyhq.com/northwind/123/application', 'ashby'),
    ('jobs.eu.lever.co/northwind/123/apply', 'lever'),
    ('careers-northwind.icims.com/jobs/123/engineer/job', 'icims'),
    ('northwind.icims.com/jobs/123', 'icims'),
    ('jobs.smartrecruiters.com/Northwind/123-engineer', 'smartrecruiters'),
    ('apply.workable.com/northwind/j/123', 'workable'),
    ('northwind.recruitee.com/o/engineer', 'recruitee'),
    ('jobs.jobvite.com/northwind/job/123', 'jobvite'),
    ('northwind.eightfold.ai/careers/job/123', 'eightfold'),
    ('northwind.taleo.net/careersection/ex/jobdetail.ftl?job=123', 'taleo'),
])
def test_shared_board_scopes_a_search_but_never_proves_a_match(url, provider):
    posting = 'https://' + url
    job = dict(company='North Wind', url='https://freehire.me/jobs/sample', employer_url=posting)
    assert not identity(posting)
    expected = posting_identity(job)
    assert expected == {'tenant': f'{provider}:northwind'}
    assert not proof(expected, identity('northwind.com', 'linkedin.com/company/northwind'))
    assert not proof(expected, expected)


@pytest.mark.parametrize('url', [
    'https://jobs.lever.co.fake.test/northwind/123',
    'https://jobs.ashbyhq.com/',
    'https://careers.icims.com/jobs/123',
    'https://jobs.ashbyhq.com/%2Fnorthwind/123',
    'https://user@northwind.wd1.myworkdayjobs.com/jobs',
    'https://[bad-host',
    'https://freehire.me/jobs/northwind',
])
def test_missing_or_malformed_tenants_do_not_unlock_search(url):
    assert not posting_identity(dict(company='North Wind', url=url, company_token='north-wind'))


def test_workday_recovers_readable_search_name_without_inventing_a_website():
    job = dict(company='northwind', company_token='north-wind', description='North Wind is hiring.',
               url='https://northwind.wd12.myworkdayjobs.com/site/job/123')
    assert posting_company(job) == 'North Wind'
    assert posting_identity(job) == {'tenant': 'workday:northwind'}
    assert posting_company({**job, 'description': ''}) == 'North Wind'
    assert posting_company({**job, 'company': 'northwind.wd12.myworkdayjobs.com/site'}) == 'North Wind'
    assert posting_company({**job, 'company': 'Northwind Labs'}) == 'Northwind Labs'


def test_first_party_proof_wins_over_board_but_conflicting_domains_do_not():
    job = dict(company='Northwind', apply_url='https://jobs.lever.co/northwind/123')
    first_party = posting_identity({**job, 'description': 'https://careers.northwind.com/jobs and @northwind.com'})
    assert proof(first_party, identity('northwind.com')) == 'northwind.com'
    assert not proof(first_party, identity('northwind.io'))
    assert posting_identity({**job, 'description': 'jobs@northwind.com or jobs@northwind.io'}) == {
        'tenant': 'lever:northwind'}
    assert posting_identity({**job, 'company_domain': 'joinnorthwind.test'}) == {'domain': 'joinnorthwind.test'}


def test_wrapping_label_uses_observed_tenant_brand():
    job = dict(company='LinkedIn Job Wrapping', url='https://job-boards.greenhouse.io/northwindlinkedin/jobs/123',
               description='At Northwind we build tools.')
    assert posting_company(job) == 'Northwind'

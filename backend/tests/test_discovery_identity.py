from career_agent.job_identity import canonical_posting, equivalent_jobs
from career_agent.filters import check_filters
from career_agent.learning import assess_fit
from career_agent.postings import inspect_posting


def test_platform_aliases_preserve_requisitions():
    assert canonical_posting('https://boards.greenhouse.io/acme/jobs/123?gh_src=abc') == canonical_posting('https://job-boards.greenhouse.io/acme/jobs/123')
    assert equivalent_jobs({'url':'https://www.linkedin.com/jobs/view/test-123456', 'application_url':'https://jobs.ashbyhq.com/acme/abc/application'}, {'url':'https://jobs.ashbyhq.com/acme/abc'})
    assert not equivalent_jobs({'url':'https://jobs.ashbyhq.com/acme/abc'}, {'url':'https://jobs.ashbyhq.com/acme/def'})
    assert canonical_posting('https://example.com/jobs?id=1&utm_source=x') == 'https://example.com/jobs?id=1'
    assert canonical_posting('https://example.com/jobs?id=1') != canonical_posting('https://example.com/jobs?id=2')


def test_onsite_conflict_and_remote_uncertainty():
    job = {'title':'Project Manager','company':'Acme','description':'Projects','location':'New York, NY','remote_status':'onsite'}
    prefs = {'locations':['Chicago'], 'must_have':['location']}
    assert next(c for c in check_filters(job,prefs) if c['filter']=='location')['status']=='conflict'
    job['remote_status']='remote'
    assert next(c for c in check_filters(job,prefs) if c['filter']=='location')['status']=='unknown'
    prefs['locations'].append('New York')
    assert next(c for c in check_filters(job,prefs) if c['filter']=='location')['status']=='clear'


def test_exclusions_match_terms_not_substrings():
    job = {'title':'Operations','company':'Peak','description':'Maintain systems'}
    checks=check_filters(job,{'excluded_keywords':'AI','excluded_companies':'EA'})
    assert all(c['status']=='clear' for c in checks)


def test_semantic_role_alignment_and_soft_seniority():
    job = {'title':'Deployment Lead','description':'Required qualifications\n10+ years of implementation experience.', 'role_alignment':{'relationship':'direct','rationale':'Owns customer implementation programs'},'filter_checks':[{'filter':'location','status':'clear','importance':'required'}]}
    assert assess_fit(job,{'target_roles':'Implementation Manager'})['label']=='strong_match'
    remembered=[{'id':'old','signal':{'reason_code':'too_senior','years':10}}]
    assert assess_fit(job,{'target_roles':'Implementation Manager'},memories=remembered)['label']=='stretch'
    job['role_alignment']['relationship']='adjacent'
    assert assess_fit(job,{'target_roles':'Implementation Manager'})['label']=='stretch'


def test_read_timestamp_is_fetch_time_not_posted_date():
    page=inspect_posting({'url':'https://example.com/jobs/1','title':'Engineer'}, 'Responsibilities: '+ 'Build useful systems. '*20)
    assert page['fetched_at']
    assert not page.get('source_posted_at')

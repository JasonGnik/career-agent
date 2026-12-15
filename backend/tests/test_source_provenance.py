"""Synthetic Freehire evidence through Finder's saved posting JSON."""
import json
from datetime import date

import pytest

from career_agent.finder.backlog import Backlog, company_key
from career_agent.finder.criteria import Criteria, JobRecord, rejection
from career_agent.finder.freehire import opening
from career_agent.job_identity import canonical_posting
from career_agent.store import Store


@pytest.mark.parametrize('fields,category,department,source,codes,location', [
    (dict(category=' Healthcare ', department=' Surgery ', location=' Toronto ', cities=['Paris'],
          countries=['CA', 'us']), 'Healthcare', 'Surgery', 'Toronto', ('ca', 'us'),
     'Toronto; Canada; United States'),
    (dict(location={}, cities=[' Lima ', None, 'Lima', 'Cusco'], countries=['PE', 'pe', 'zz', 'US',
          'USA', 123, {}, 'éx', 'KR', 'EU', ' tv ']), '', '', 'Lima, Cusco', ('pe', 'us', 'tv'), 'Lima, Cusco'),
    (dict(team='Kitchen', category=[], department={}, countries='us', cities='Boston',
          enrichment=dict(department='Dining')), '', '', '', (), ''),
    (dict(countries=['US', 'us', 'bad']), '', '', '', ('us',), 'United States; United States; bad'),
    (dict(location='Remote', countries=['gb', 'jp', 'fr', 'de']), '', '', 'Remote',
     ('gb', 'jp', 'fr', 'de'), 'Remote'),
    ({}, '', '', '', (), ''),
])
def test_freehire_saved_evidence(tmp_path, fields, category, department, source, codes, location):
    job = opening(dict(company='Example', title='Nurse', public_slug='example-nurse', **fields))
    store = Store(tmp_path)
    backlog = Backlog(store, 'test')
    assert backlog.save('run', job, canonical_posting(job.url), company_key(job.company))
    with store.db() as db:
        saved = json.loads(db.execute('SELECT posting FROM finder_jobs').fetchone()[0])
    for record in (job, JobRecord(**saved)):
        assert (record.category, record.department) == (category, department)
        assert (record.source_location, record.country_codes) == (source, codes)
        assert record.location == location


def test_legacy_record_and_new_evidence_have_same_filter_result():
    legacy = JobRecord('Example', 'Nurse', 'Chicago', 'https://example.org/job', None, 'Patient care.',
                       'freehire_search', 'freehire')
    assert legacy.category == legacy.department == ''
    assert legacy.source_location is None and legacy.country_codes == ()
    job = opening(dict(company='Example', title='Nurse', url=legacy.url, description=legacy.description,
                       location='Chicago',
                       category='Overnight', department='Overnight', countries=['ca', 'gb', 'jp', 'fr']))
    criteria = Criteria(enabled_routes=['freehire_search'], target_roles=['Nurse'], locations=['Chicago'],
                        dealbreakers=['overnight'])
    for record in (legacy, job):
        assert rejection(record, criteria, date(2026, 12, 14)) is None

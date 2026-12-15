from dataclasses import replace

import pytest

from career_agent.finder.backlog import Backlog, company_key
from career_agent.finder.criteria import JobRecord
from career_agent.finder.seen import SeenJobs, identity_keys, seen_jobs
from career_agent.job_identity import canonical_posting
from career_agent.store import Store


JOB = JobRecord('Example Inc.', 'Sr. Engineer II, Storage', 'Austin, TX',
                'https://jobs.example.test/view?id=1&utm_source=board', None, '', 'feed', 'one')
COPY = replace(JOB, company='Example', title='Senior Engineer II - Storage (Reposted)',
               location='Austin, Texas', url='https://other.test/jobs/7', board='two')


def test_run_matches_reposts_without_merging_distinct_roles():
    seen = SeenJobs()
    assert not seen.contains(JOB)
    seen.add(JOB)
    seen.add(JOB)
    assert seen.contains(COPY)
    for title in ('Senior Engineer I, Storage', 'Engineer II, Storage',
                  'Senior Engineer II, Networking', 'Senior Engineer II'):
        assert not seen.contains(replace(COPY, title=title))
    assert not seen.contains(replace(COPY, location='Dallas, TX'))
    assert not seen.contains(replace(COPY, company='Another'))
    assert not SeenJobs().contains(JOB)


def test_tracking_alias_and_provider_matches_are_independent():
    seen = SeenJobs()
    seen.add(replace(JOB, provider_id='feed:123', apply_url='https://boards.greenhouse.io/example/jobs/99'))
    other = replace(COPY, title='Changed', company='Another')
    assert seen.contains(replace(other, url='https://jobs.example.test/view?ref=x&id=1#top'))
    assert not seen.contains(replace(other, url='https://jobs.example.test/view?id=2'))
    assert seen.contains(replace(other, url='https://job-boards.greenhouse.io/example/jobs/99?gh_src=x'))
    assert seen.contains(replace(other, provider_id='feed:123'))
    assert not seen.contains(replace(other, provider_id='other:123'))
    seen.add(replace(JOB, provider_id='123'))
    assert not seen.contains(replace(other, provider_id='123'))
    assert seen.contains(replace(other, board='one', provider_id='123'))


@pytest.mark.parametrize('missing', [{'company': ''}, {'title': 'Unknown title'}, {'location': 'Unknown'}])
def test_no_identity_from_partial_evidence(missing):
    job = replace(JOB, url='', apply_url='https://example.test/careers?utm_source=board',
                  discovery_url='https://example.test/board', provider_id=' ', **missing)
    assert not identity_keys(job)
    seen = SeenJobs()
    seen.add(job)
    assert not seen.contains(job)


def save(store, scope='a', job=JOB):
    return Backlog(store, scope).save('run', job, canonical_posting(job.url), company_key(job.company))


@pytest.mark.parametrize('history', ['no', 'skipped', 'saved', 'applied', 'weekly', 'legacy', 'card'])
def test_scoped_history(tmp_path, history):
    store = Store(tmp_path)
    job_id = save(store)
    assert not seen_jobs(store, 'a').contains(JOB)
    if history == 'no':
        store.put('a', 'eval_label', str(job_id), {'label': 'no', 'job_id': job_id})
    elif history == 'weekly':
        with store.db() as db:
            db.execute("INSERT INTO weekly_picks VALUES ('a','2025-01-06',?)", (job_id,))
    elif history == 'legacy':
        with store.db() as db:
            db.execute("""INSERT INTO runs VALUES ('run','a','done',
                        json_object('agent','apply_deck','stage','prepare','finder_id',?), '2025-01-06')""",
                       (job_id,))
    elif history == 'card':
        store.put('a', 'apply_card', f'finder-{job_id}', {'finder_id': job_id, 'job': vars(JOB), 'status': 'ready'})
    else:
        Backlog(store, 'a').mark(job_id, 'no' if history == 'skipped' else None, '', status=history)
    seen = seen_jobs(store, 'a')
    assert seen.contains(COPY)
    assert not seen.contains(replace(COPY, location='Dallas, TX'))
    assert not seen_jobs(store, 'b').contains(JOB)


def test_foreign_links_and_automatic_rechecks_do_not_hide_inventory(tmp_path):
    store = Store(tmp_path)
    job_id = save(store)
    store.put('b', 'eval_label', str(job_id), {'label': 'no'})
    with store.db() as db:
        db.execute("INSERT INTO weekly_picks VALUES ('b','2025-01-06',?)", (job_id,))
        db.execute("""INSERT INTO runs VALUES ('run','a','done',
                    json_object('agent','apply_deck','stage','prepare','offline',1,'finder_id',?), '2025-01-06')""",
                   (job_id,))
    Backlog(store, 'a').mark(job_id, None, 'recheck: expired posting window', status='skipped')
    assert not seen_jobs(store, 'a').contains(JOB)


def test_application_snapshot_before_finder_exists(tmp_path):
    store = Store(tmp_path)
    record = {'status': 'prepared', 'job': {**vars(JOB), 'employer_url': 'https://example.test/42'},
              'url': 'https://example.test/43'}
    store.put('a', 'application', 'one', record)
    before = seen_jobs(store, 'a')
    store.put('a', 'application', 'one', {**record, 'status': 'submitted'})
    assert not before.contains(JOB)
    seen = seen_jobs(store, 'a')
    assert seen.contains(COPY)
    for url in ('https://example.test/42', 'https://example.test/43'):
        assert seen.contains(replace(COPY, url=url, title='Changed'))
    assert not seen_jobs(store, 'b').contains(JOB)


def test_card_links_and_snapshot_aliases(tmp_path):
    store = Store(tmp_path)
    job_id = save(store)
    card = {'finder_id': job_id, 'job': {'source_aliases': [{'url': 'https://example.test/8'}]}}
    store.put('a', 'apply_card', 'card', {**card, 'offline': True})
    assert not seen_jobs(store, 'a').contains(JOB)
    store.put('a', 'apply_card', 'card', card)
    seen = seen_jobs(store, 'a')
    assert seen.contains(COPY)
    assert seen.contains(replace(COPY, title='Changed', url='https://example.test/8?utm_source=x'))


def test_remote_repost_keeps_specialization_and_non_latin_employer():
    seen = SeenJobs()
    seen.add(replace(JOB, company='示例', title='C++ Developer (Remote)', location='Remote'))
    copy = replace(COPY, company='示例', title='Repost: C++ Developer', location='remote')
    assert seen.contains(copy)
    assert not seen.contains(replace(copy, title='C# Developer'))
    assert not seen.contains(replace(copy, company='样本'))


def test_submitted_timestamp_survives_later_status(tmp_path):
    store = Store(tmp_path)
    store.put('a', 'application', 'one', {'submitted_at': '2025-01-01', 'status': 'withdrawn',
                                         'job': vars(JOB)})
    assert seen_jobs(store, 'a').contains(COPY)

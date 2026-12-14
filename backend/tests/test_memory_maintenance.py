from datetime import datetime, timedelta, timezone

from career_agent.applications import save_application_profile
from career_agent.ats_drafting import draft_form
from career_agent.ats_schema import ApplicationForm, FormField
from career_agent.memory_maintenance import (
    maintain_due, maintain_memory, maintained_answers, maintained_evidence, maintenance_status,
)
from career_agent.profile_facts import edit_fact, profile_facts
from career_agent.store import Store


def test_idle_pass_improves_recall_with_original_evidence(tmp_path):
    store = Store(tmp_path)
    url = 'https://www.linkedin.com/in/synthetic'
    profile = save_application_profile(store, 'a', {'linkedin_url': url})
    rows = profile_facts(store, 'a')
    form = ApplicationForm(ats='greenhouse', board='test', job_id='1', title='Engineer',
                           apply_url='https://job-boards.greenhouse.io/test/jobs/1', source_url='',
                           fields=[FormField(id='q', name='q', label='Where can we find you on LinkedIn?',
                                             type='text', raw_type='text', required=True)])

    def recall():
        answers = {**maintained_answers(store, 'a'), **profile['answers']}
        return draft_form(form, {**profile, 'answers': answers}, {},
                          fact_evidence=maintained_evidence(store, 'a')).answers['q']

    assert recall().value is None
    at = datetime.now(timezone.utc)
    maintain_due(store, at=at)
    after = recall()
    assert after.value == url
    citation, = after.evidence
    assert rows[0].items() <= citation.items()
    assert maintained_answers(store, 'b') == {}
    assert profile_facts(store, 'a') == rows
    maintain_due(Store(tmp_path), at=at + timedelta(hours=23))
    assert maintenance_status(store, 'a')['checked_at'] == at.isoformat()
    maintain_due(store, at=at + timedelta(days=1))
    assert maintenance_status(store, 'a')['checked_at'] == (at + timedelta(days=1)).isoformat()


def test_conflicts_and_corrections_invalidate_citations_between_passes(tmp_path):
    store = Store(tmp_path)
    save_application_profile(store, 'a', {'notice_period': '2 weeks'})
    maintain_memory(store, 'a')
    assert maintained_answers(store, 'a') == {'Notice period': '2 weeks'}
    save_application_profile(store, 'a', {'notice_period': '2 weeks', 'answers': {'Notice': '4 weeks'}})
    assert maintained_answers(store, 'a') == {}
    assert maintained_evidence(store, 'a') == {}
    rows = profile_facts(store, 'a')
    conflict = maintain_memory(store, 'a')
    assert conflict['flags'] == [dict(kind='conflict', question='Notice period',
                                     fact_ids=[r['id'] for r in rows])]
    assert conflict['aliases'] == {}
    edit_fact(store, 'a', rows[1]['id'], '2 weeks')
    assert maintenance_status(store, 'a')['flags'] == []
    agreed = maintain_memory(store, 'a')
    assert len(agreed['families']) == 1 and len(agreed['families'][0]['fact_ids']) == 2
    assert agreed['aliases'] == {}  # The explicit answer already covers this family.
    edit_fact(store, 'a', rows[0]['id'])
    assert maintain_memory(store, 'a')['aliases'] == {}


def test_unconfirmed_and_stale_sources_never_gain_an_alias(tmp_path):
    store = Store(tmp_path)
    save_application_profile(store, 'a', {'notice_period': '10 days', 'linkedin_url': 'linkedin.com/in/test'})
    with store.db() as db:
        db.execute("UPDATE profile_facts SET source_kind='resume' WHERE key='identity.linkedin_url'")
    rows = profile_facts(store, 'a')
    assert maintain_memory(store, 'a')['aliases'].keys() == {'Notice period'}
    at = datetime.now(timezone.utc) + timedelta(days=181)
    report = maintain_memory(store, 'a', at=at)
    assert [f['kind'] for f in report['flags']] == ['stale']
    assert maintained_answers(store, 'a') == {}
    assert profile_facts(store, 'a') == rows


def test_removal_immediately_withdraws_alias_even_with_other_scopes(tmp_path):
    store = Store(tmp_path)
    for scope in ('a', 'b'):
        save_application_profile(store, scope, {'notice_period': '2 weeks'})
        maintain_memory(store, scope)
    row, = profile_facts(store, 'a')
    edit_fact(store, 'a', row['id'])
    rows = profile_facts(store, 'a') + profile_facts(store, 'b')
    assert maintained_answers(store, 'a', facts=rows) == {}
    assert maintained_evidence(store, 'a', facts=rows) == {}
    assert maintained_answers(store, 'b', facts=rows) == {'Notice period': '2 weeks'}
    assert maintain_memory(store, 'a')['aliases'] == {}


def test_failed_scope_does_not_block_other_candidates(tmp_path, monkeypatch, caplog):
    store = Store(tmp_path)
    for scope in ('a', 'b'):
        save_application_profile(store, scope, {'notice_period': '2 weeks'})

    def fail_one(store, scope, **kwargs):
        if scope == 'a':
            raise ValueError('private answer')
        return maintain_memory(store, scope, **kwargs)

    monkeypatch.setattr('career_agent.memory_maintenance.maintain_memory', fail_one)
    maintain_due(store)
    assert 'private answer' not in caplog.text
    assert maintained_answers(store, 'a') == {}
    assert maintained_answers(store, 'b') == {'Notice period': '2 weeks'}

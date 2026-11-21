"""Offline regressions for campaign handoffs, resume, artifacts and accounting."""
import pytest

from career_agent.campaigns import (
    advance_campaigns, campaign_view, create_campaign, resume_campaign,
)
from career_agent.store import Store
from career_agent.writing_store import enqueue_writing


SCOPE = 'local-candidate'


@pytest.fixture
def store(tmp_path, monkeypatch):
    from career_agent.relevance import Relevance
    monkeypatch.setattr('career_agent.relevance.rate_queue_job', lambda *args: Relevance(tier='fit', score=2, reason='Matches.'))
    result = Store(tmp_path)
    result.put(SCOPE, 'document', 'resume', {
        'name': 'resume.txt',
        'text': 'Led implementation projects and trained customers on workflow software.',
    })
    return result


@pytest.fixture
def job():
    return {'id': 'job-1', 'title': 'Implementation Specialist', 'company': 'Example',
            'description': 'Coordinate customer onboarding projects and training.',
            'url': 'https://example.com/jobs/1', 'availability': 'page_checked'}


def campaign_for(store, job, *, company=False, cover_letter=True):
    campaign = create_campaign(store, SCOPE, {
        'source': 'web', 'max_results': 1, 'cover_letter': cover_letter,
        'company_research': company, 'recruiter_research': False,
    })
    store.finish(SCOPE, campaign['discovery_run_id'], 'completed', {'jobs': [job]})
    advance_campaigns(store)
    return store.get(SCOPE, 'campaign', campaign['id'])


def run_by_id(store, run_id):
    return next(run for run in store.runs(SCOPE) if run['id'] == run_id)


def draft_report():
    return {'status': 'draft_ready', 'resume_text': 'Reviewable resume draft.',
            'cover_letter_text': 'Reviewable cover letter draft.', 'review_required': True}


def company_report(job):
    return {'job_id': job['id'], 'company': job['company'], 'findings': [{
        'citations': [{'source_id': 'company-page',
                       'quote': 'Example makes software for onboarding teams.'}],
    }]}


@pytest.mark.parametrize('active_status', ['queued', 'running'])
def test_active_research_only_reuses_identical_job_snapshot(store, job, active_status):
    first = store.enqueue_research(SCOPE, job, ['company'])['company']
    store.finish(SCOPE, first, active_status, {})
    assert store.enqueue_research(SCOPE, job, ['company'])['company'] == first
    changed = {**job, 'description': 'Manage warehouse operations and inventory systems.'}
    assert store.enqueue_research(SCOPE, changed, ['company'], create=False) is None
    second = store.enqueue_research(SCOPE, changed, ['company'])['company']
    assert second != first
    assert run_by_id(store, first)['job']['description'] == job['description']
    assert run_by_id(store, second)['job']['description'] == changed['description']


def test_selected_company_failure_waits_for_resume_before_writing(store, job):
    campaign = campaign_for(store, job, company=True)
    company_id = campaign['jobs'][0]['company_run_id']
    store.finish(SCOPE, company_id, 'failed', {'summary': 'Temporary source failure'})
    advance_campaigns(store)
    waiting = store.get(SCOPE, 'campaign', campaign['id'])
    assert waiting['status'] == 'partial'
    assert not waiting['jobs'][0].get('writing_run_id')
    assert not [run for run in store.runs(SCOPE) if run['agent'] == 'writing']

    resume_campaign(store, SCOPE, campaign['id'])
    assert run_by_id(store, company_id)['status'] == 'queued'
    store.finish(SCOPE, company_id, 'completed', {'report': company_report(job)})
    advance_campaigns(store)
    resumed = store.get(SCOPE, 'campaign', campaign['id'])
    writer = run_by_id(store, resumed['jobs'][0]['writing_run_id'])
    assert writer['snapshot']['company_evidence_ids']
    assert len([run for run in store.runs(SCOPE) if run['agent'] == 'writing']) == 1
    store.finish(SCOPE, writer['id'], 'completed', {'writing_report': draft_report()})
    advance_campaigns(store)
    assert store.get(SCOPE, 'campaign', campaign['id'])['status'] == 'completed'


@pytest.mark.parametrize('report', [
    None,
    {**draft_report(), 'status': 'incomplete'},
    {**draft_report(), 'resume_text': '   '},
    {**draft_report(), 'cover_letter_text': ''},
    {**draft_report(), 'review_required': False},
])
def test_completed_writer_requires_requested_reviewable_artifacts(store, job, report):
    campaign = campaign_for(store, job)
    writer_id = campaign['jobs'][0]['writing_run_id']
    store.finish(SCOPE, writer_id, 'completed', {'writing_report': report})
    advance_campaigns(store)
    result = store.get(SCOPE, 'campaign', campaign['id'])
    assert result['status'] == 'partial'
    assert result['jobs'][0]['status'] == 'needs_attention'
    assert result['jobs'][0]['draft_ready'] is False


def test_resume_only_campaign_does_not_require_cover_letter(store, job):
    campaign = campaign_for(store, job, cover_letter=False)
    store.finish(SCOPE, campaign['jobs'][0]['writing_run_id'], 'completed', {
        'writing_report': {**draft_report(), 'cover_letter_text': None},
    })
    advance_campaigns(store)
    assert store.get(SCOPE, 'campaign', campaign['id'])['status'] == 'completed'


def test_active_resume_is_noop_preserving_worker_checkpoint(store, job):
    campaign = campaign_for(store, job)
    writer_id = campaign['jobs'][0]['writing_run_id']
    store.finish(SCOPE, writer_id, 'running', {'checkpoint_marker': 'saved-model-result'})
    advance_campaigns(store)
    before = store.get(SCOPE, 'campaign', campaign['id'])
    runs_before = store.runs(SCOPE)
    assert before['status'] == 'preparing'
    for _ in range(2):
        result = resume_campaign(store, SCOPE, campaign['id'])
        assert result['jobs'][0]['writing_run_id'] == writer_id
        assert store.get(SCOPE, 'campaign', campaign['id']) == before
        assert store.runs(SCOPE) == runs_before


def test_successful_company_resume_creates_new_revision_of_legacy_draft(store, job):
    campaign = campaign_for(store, job, company=True)
    company_id = campaign['jobs'][0]['company_run_id']
    store.finish(SCOPE, company_id, 'failed', {})
    legacy_id = enqueue_writing(store, SCOPE, job,
        parent_run_id=campaign['discovery_run_id'], campaign_id=campaign['id'],
        source_snapshot=campaign['materials_snapshot'])
    store.finish(SCOPE, legacy_id, 'completed', {'writing_report': draft_report()})
    legacy_before = run_by_id(store, legacy_id)
    campaign['status'] = 'partial'
    campaign['jobs'][0].update(status='needs_attention', writing_run_id=legacy_id)
    store.put(SCOPE, 'campaign', campaign['id'], campaign)

    resume_campaign(store, SCOPE, campaign['id'])
    store.finish(SCOPE, company_id, 'completed', {'report': company_report(job)})
    advance_campaigns(store)
    result = store.get(SCOPE, 'campaign', campaign['id'])
    item = result['jobs'][0]
    assert item['writing_run_id'] != legacy_id
    assert item['prior_writing_run_ids'] == [legacy_id]
    assert run_by_id(store, item['writing_run_id'])['snapshot']['company_evidence_ids']
    assert run_by_id(store, legacy_id) == legacy_before
    advance_campaigns(store)
    assert store.get(SCOPE, 'campaign', campaign['id'])['jobs'][0] == item


def test_campaign_cost_preserves_prior_draft_revisions_without_double_count(store, job):
    campaign = campaign_for(store, job)
    first_writer = campaign['jobs'][0]['writing_run_id']
    store.finish(SCOPE, first_writer, 'completed', {'writing_report': draft_report()})
    next_writer = enqueue_writing(store, SCOPE, job, company_report=company_report(job),
        parent_run_id=campaign['discovery_run_id'], campaign_id=campaign['id'],
        source_snapshot=campaign['materials_snapshot'])
    assert first_writer != next_writer
    campaign['jobs'][0].update(writing_run_id=next_writer,
                              prior_writing_run_ids=[first_writer, first_writer])
    for run_id, actual in [(campaign['discovery_run_id'], .01),
                           (first_writer, .02), (next_writer, .03)]:
        charge = store.reserve(SCOPE, run_id, .1, 5, 1)
        store.settle(SCOPE, charge, actual)
    store.reserve(SCOPE, next_writer, .04, 5, 1)
    view = campaign_view(store, SCOPE, campaign)
    assert view['cost']['estimated_usd'] == pytest.approx(.06)
    assert view['cost']['reserved_usd'] == pytest.approx(.04)
    assert view['reused_runs'] == 0

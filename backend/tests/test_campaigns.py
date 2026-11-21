import pytest
from career_agent.store import Store
from career_agent.campaigns import create_campaign, advance_campaigns, resume_campaign, campaign_view
from career_agent.writing_store import save_material

REPORT = {'status': 'draft_ready', 'resume_text': 'Led customer onboarding projects and training.',
          'cover_letter_text': 'My customer onboarding experience is relevant to this role.', 'review_required': True}


@pytest.fixture(autouse=True)
def fake_relevance(monkeypatch):
    from career_agent.relevance import Relevance
    monkeypatch.setattr('career_agent.relevance.rate_queue_job', lambda *args: Relevance(tier='fit', score=2, reason='Matches.'))


def test_out_campaign_job_never_reaches_the_writer(tmp_path):
    store = Store(tmp_path)
    campaign = setup(store, 2)
    first, second = jobs(2)
    store.finish('local-candidate', campaign['discovery_run_id'], 'completed', {'jobs': [{**first, 'fit_tier': 'out'}, second]})
    advance_campaigns(store)
    saved = store.get('local-candidate', 'campaign', campaign['id'])
    assert [item['job_id'] for item in saved['jobs']] == [second['id']]
    assert saved['jobs'][0]['job_snapshot']['fit_tier'] == 'fit'


def setup(store, count):
    store.put('local-candidate', 'document', 'resume1', {'name': 'resume.txt', 'text': 'Led customer onboarding projects and trained users on workflow software.'})
    return create_campaign(store, 'local-candidate', {'source': 'web', 'max_results': count, 'cover_letter': True, 'company_research': False, 'recruiter_research': False})


def jobs(count):
    return [{'id': f'job-{i}', 'title': 'Implementation Specialist', 'company': 'Example',
             'description': 'Coordinate customer onboarding projects and training.',
             'url': f'https://example.com/jobs/{i}', 'availability': 'page_checked'} for i in range(count)]


@pytest.mark.parametrize('count', [5, 20])
def test_complete_batch_and_repeat_advance_never_duplicates_work(tmp_path, count):
    store = Store(tmp_path); scope = 'local-candidate'
    c = setup(store, count)
    store.finish(scope, c['discovery_run_id'], 'completed', {'jobs': jobs(count)})
    advance_campaigns(store); advance_campaigns(store)
    writing = [r for r in store.runs(scope) if r['agent'] == 'writing']
    assert len(writing) == count
    for run in writing:
        store.finish(scope, run['id'], 'completed', {'summary': 'Drafts ready for review', 'writing_report': REPORT})
    advance_campaigns(Store(tmp_path))
    result = store.get(scope, 'campaign', c['id'])
    assert result['status'] == 'completed'
    assert len(result['jobs']) == count
    assert all(j['status'] == 'draft_ready' for j in result['jobs'])
    assert campaign_view(store, scope, result)['cost']['estimated_usd'] == 0


def test_materials_frozen_and_partial_discovery_still_prepares_jobs(tmp_path):
    store = Store(tmp_path); scope = 'local-candidate'
    c = setup(store, 5)
    save_material(store, scope, 'resume_variant', 'New resume', 'Completely changed resume created after the campaign started.')
    store.finish(scope, c['discovery_run_id'], 'partial', {'jobs': jobs(2), 'stop_reason': 'source_exhausted'})
    advance_campaigns(store)
    writing = [r for r in store.runs(scope) if r['agent'] == 'writing']
    assert len(writing) == 2
    assert all(r['snapshot']['resume_base']['source_id'] == 'document:resume1' for r in writing)
    for r in writing: store.finish(scope, r['id'], 'completed', {'writing_report': REPORT})
    advance_campaigns(store)
    result = store.get(scope, 'campaign', c['id'])
    assert result['status'] == 'partial' and result['stop_reason'] == 'source_exhausted'


def test_one_invalid_posting_does_not_stop_other_jobs(tmp_path):
    store = Store(tmp_path); scope = 'local-candidate'; c = setup(store, 5)
    rows = jobs(5); rows[0]['availability'] = 'closed'
    store.finish(scope, c['discovery_run_id'], 'completed', {'jobs': rows})
    advance_campaigns(store)
    assert len([r for r in store.runs(scope) if r['agent'] == 'writing']) == 4
    assert store.get(scope, 'campaign', c['id'])['jobs'][0]['status'] == 'needs_attention'


def test_restart_preserves_completed_stages_and_uncertain_calls_block_resume(tmp_path):
    store = Store(tmp_path); scope = 'local-candidate'; c = setup(store, 1)
    store.finish(scope, c['discovery_run_id'], 'completed', {'jobs': jobs(1)})
    advance_campaigns(store)
    run = store.claim(); assert run['payload']['agent'] == 'writing'
    Store(tmp_path).recover()
    advance_campaigns(store)
    charge = store.reserve(scope, run['id'], .1, 5, 1)
    with pytest.raises(ValueError, match='uncertain'):
        resume_campaign(store, scope, c['id'])
    store.settle(scope, charge, .01)
    resume_campaign(store, scope, c['id'])
    assert store.claim()['id'] == run['id']
    assert next(r for r in store.runs(scope) if r['id'] == c['discovery_run_id'])['status'] == 'completed'

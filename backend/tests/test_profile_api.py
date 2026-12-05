from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from career_agent.api import LOCAL_SCOPE, create_app
from career_agent.config import settings
from test_application_approvals import workspace as approval_workspace

FILES = Path(__file__).parent / 'fixtures' / 'profile'


def test_profile_api_round_trip_and_origin_guard(tmp_path):
    app = create_app(tmp_path)
    with TestClient(app) as client:
        assert client.get('/profile').json()['facts'] == []
        for kind in ('resume', 'linkedin'):
            name = kind + '.pdf'
            res = client.post('/profile/import/' + kind, files={'file': (name, (FILES / name).read_bytes(), 'application/pdf')})
            assert res.status_code == 200
            original = client.get('/documents/' + res.json()['id'] + '/original')
            assert original.content == (FILES / name).read_bytes()
        view = client.get('/profile').json()
        email = next(f for f in view['facts'] if f['key'] == 'identity.email')
        url = '/profile/facts/' + email['id']
        body = {'answer': 'new-address@example.test'}
        assert client.patch(url, headers={'Origin': 'https://example.test'}, json=body).status_code == 403
        updated = client.patch(url, json=body).json()
        assert updated['source_kind'] == 'user_edit' and updated['quote'] == body['answer']
        assert client.patch(url, json=body).status_code >= 400
        assert client.delete('/profile/facts/' + updated['id']).json()['status'] == 'declined'
        assert client.get('/profile').json()['application_profile']['email'] == ''
        assert client.patch('/profile/facts/missing', json=body).status_code == 404
        assert client.delete('/profile/facts/missing').status_code == 404
        questions = client.get('/profile/interview/next?limit=100').json()
        key = 'criteria.travel_limit'
        assert key in {q['id'] for q in questions} and 'identity.linkedin_url' not in {q['id'] for q in questions}
        answer = {'question_id': key, 'answer': 'no more than 25% travel'}
        assert client.post('/profile/interview/answers', json=answer).json()['value'] == 25
        assert client.post('/profile/interview/answers', json={**answer, 'question_id': 'invented'}).status_code == 422
        assert client.get('/profile/criteria').json() == {'travel_limit': 25}
        assert key not in {q['id'] for q in client.get('/profile/interview/next?limit=100').json()}
        job = {'title': 'Example analyst', 'description': 'Travel up to 30%.'}
        app.state.store.put(LOCAL_SCOPE, 'job', 'one', job)
        expected = client.post('/profile/criteria/match', json={'job': job}).json()
        assert expected['met'] == 0 and expected['total'] == 1
        item, = expected['items']
        assert item['status'] == 'miss' and '30%' in item['job_evidence']
        assert client.post('/profile/criteria/match', json={'job_id': 'one'}).json() == expected
        assert client.post('/profile/criteria/match', json={'job_id': 'missing'}).status_code == 404
        assert client.post('/profile/criteria/match', json={}).status_code == 422
        assert len(client.get('/state').json()['documents']) == 1
        assert not app.state.store.runs(LOCAL_SCOPE)


@pytest.mark.parametrize(('kind', 'name', 'data', 'mime', 'status'), [
    ('linkedin', 'file.txt', b'Example plain text resume', 'text/plain', 415),
    ('resume', 'file.pdf', b'Example invalid pdf file', 'application/pdf', 422),
    ('resume', 'file.docx', b'Invalid', 'application/octet-stream', 422),
    ('resume', 'file.txt', b'x' * 5_000_001, 'text/plain', 413),
    ('resume', 'file.txt', b'Example plain text resume', 'image/png', 415),
], ids=['linkedin-pdf-only', 'invalid-pdf', 'invalid-docx', 'size-limit', 'mime'])
def test_rejected_uploads_leave_no_facts(tmp_path, kind, name, data, mime, status):
    with TestClient(create_app(tmp_path)) as client:
        response = client.post('/profile/import/' + kind, files={'file': (name, data, mime)})
        assert response.status_code == status and client.get('/profile').json()['facts'] == []


def test_step_model_config_without_live_execution(monkeypatch, tmp_path):
    monkeypatch.setenv('CAREER_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('CAREER_OPPORTUNITY_MODEL', 'base-model')
    monkeypatch.setenv('CAREER_PROFILE_IMPORT_MODEL', '')
    monkeypatch.setenv('CAREER_INTERVIEW_MODEL', 'interview-model')
    config = settings()
    assert config['CAREER_PROFILE_IMPORT_MODEL'] == 'claude-haiku-5-5'
    assert config['CAREER_INTERVIEW_MODEL'] == 'interview-model'


def test_review_card_uses_saved_job_and_current_criteria(tmp_path, approval_workspace):
    store, _, prepare = approval_workspace
    review = prepare('one')
    store.put(LOCAL_SCOPE, 'job', 'one', {**store.get(LOCAL_SCOPE, 'job', 'one'), 'travel_percent': 30})
    with TestClient(create_app(tmp_path)) as client:
        response = client.post('/profile/interview/answers', json={
            'question_id': 'criteria.travel_limit', 'answer': '25%'})
        assert response.status_code == 200
        card, = client.get('/state').json()['application_reviews']
    assert card['draft_version'] == review['draft_version']
    assert card['criteria_match']['met'] == 0 and card['criteria_match']['total'] == 1
    assert card['criteria_match']['items'][0]['detail'] == 'Travel up to 30% vs your limit 25%.'
    assert not store.all(LOCAL_SCOPE, 'application_approval')


def test_interview_reuses_only_current_scoped_saved_posting_clauses(tmp_path):
    from career_agent.packet_materials import digest

    app = create_app(tmp_path)
    store = app.state.store
    description = 'NetSuite and CPA required. Figma preferred.'
    job = dict(title='Analyst', company='Example Mill', description=description)
    store.put(LOCAL_SCOPE, 'job', 'current', job)
    store.put(LOCAL_SCOPE, 'job', 'new', dict(description='Requirements:\n- SQL\nPreferred:\n- Python'))
    store.put('other', 'job', 'unrelated', dict(requirements=['Terraform']))
    rows = [dict(quote='NetSuite', priority='required'), dict(quote='CPA', priority='required'),
            dict(quote='Figma', priority='preferred')]
    packet = dict(job_id='current', job=job, resume=dict(requirement_map=dict(requirements=rows)))
    version = digest(packet)
    store.put(LOCAL_SCOPE, 'review_packet', version, dict(content=packet))
    store.put(LOCAL_SCOPE, 'review_packet_head', 'current', dict(draft_version=version))
    with TestClient(app) as client:
        path = '/profile/interview/next?limit=100'
        questions = {q['id']: q for q in client.get(path).json()}
        assert {qid for qid in questions if qid.startswith('fact_gap.')} == {'fact_gap.netsuite', 'fact_gap.sql'}
        assert 'application.required_licenses.cpa' in questions
        response = client.post('/profile/interview/answers', json=dict(question_id='fact_gap.netsuite',
                                                                       answer='Yes, I reconciled invoices at the mill.'))
        assert response.status_code == 200 and response.json()['value']['experienced']
        store.put(LOCAL_SCOPE, 'job', 'current', {**job, 'description': 'New description.'})
        assert 'application.required_licenses.cpa' not in {q['id'] for q in client.get(path).json()}
        assert not store.runs(LOCAL_SCOPE)

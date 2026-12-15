import json
import subprocess
from pathlib import Path

import pytest
from career_agent.accounts import gateway
from career_agent.api import LOCAL_SCOPE
from career_agent.apply_deck import enqueue_prep, execute_deck
from career_agent.config import settings
from career_agent.deck_answers import answer_memory
from career_agent.deck_offline import fixture_with_letter
from career_agent.finder.backlog import Backlog
from career_agent.store import Store, now
from fastapi.testclient import TestClient


def test_setup_reads_provider_preferences_only_from_selected_profile(tmp_path, monkeypatch):
    monkeypatch.delenv('CAREER_CONFIG_ENV_ONLY', raising=False)
    monkeypatch.setenv('CAREER_ISOLATED_PROFILE', '1')
    monkeypatch.setenv('CAREER_MODEL_PROVIDER', 'codex')
    (tmp_path / 'provider.json').write_text(json.dumps({'CAREER_MODEL_PROVIDER': 'claude'}))
    assert settings(tmp_path)['CAREER_MODEL_PROVIDER'] == 'claude'
    assert settings(tmp_path / 'other')['CAREER_MODEL_PROVIDER'] == 'anthropic'


@pytest.mark.parametrize('name', ['', '..', 'a/b', 'MixedCase'])
def test_setup_rejects_ambiguous_names(name):
    script = Path(__file__).resolve().parents[2] / 'scripts/setup-mac.sh'
    result = subprocess.run(['bash', script, '--profile', name], env={'PATH': '/usr/bin:/bin', 'HOME': '/tmp'},
                            check=False, capture_output=True, text=True, timeout=5)
    assert result.returncode and 'lowercase' in result.stderr


def prepare(root, name, job_id):
    store = Store(root / name / 'data')
    Backlog(store, LOCAL_SCOPE)
    url = f'https://job-boards.greenhouse.io/{name}/jobs/{job_id}'
    job = {'company': name, 'title': 'Engineer', 'url': url, 'ats': 'greenhouse', 'employer_url': url,
               'location': 'United States', 'description': 'Build reporting software.', 'employment_type': 'Contract'}
    with store.db() as db:
        db.execute("""INSERT INTO finder_jobs(id,scope,run_id,canonical_url,company_key,route,posting,created_at,status)
                      VALUES (?,?, 'fixture',?,?,'fixture',?,?,'saved')""",
                   (job_id, LOCAL_SCOPE, url, name, json.dumps(job), now()))
        unseen = dict(job, url=url + '0', employer_url=url + '0', title=name + ' Developer', location='Boston, MA')
        db.execute("""INSERT INTO finder_jobs(id,scope,run_id,canonical_url,company_key,route,posting,created_at,status)
                      VALUES (?,?, 'fixture',?,?,'fixture',?,?,'new')""",
                   (job_id * 10, LOCAL_SCOPE, unseen['url'], name, json.dumps(unseen), now()))
    store.put(LOCAL_SCOPE, 'apply_answer', 'same-key', {'question': 'Preferred team?', 'answer': name})
    enqueue_prep(store, LOCAL_SCOPE, job_id)
    run = store.claim()
    assert run['payload']['stage'] == 'prepare'
    execute_deck(store, run, reader=fixture_with_letter)


def test_two_signed_in_workspaces(tmp_path):
    users = {'orchid': 31, 'cedar': 42}
    sessions = {}
    documents = {}
    with TestClient(gateway(tmp_path, worker=False)) as client:
        assert client.get('/profile').status_code == 401
        for name, job_id in users.items():
            client.cookies.clear()
            credentials = {'name': name, 'password': 'test-only-' + name}
            account = client.post('/account/register', json=credentials)
            assert account.status_code == 200, account.text
            sessions[name] = (dict(client.cookies), account.json()['binding'])
            client.headers['X-Career-Account'] = account.json()['binding']
            assert client.post('/account/register', json=credentials).status_code == 400
            assert client.post('/account/login', json=dict(credentials, password='wrong-password')).status_code == 400
            assert client.get('/profile').json()['facts'] == []
            fields = [('legal_name', name.title() + ' Example'), ('target_roles', name + ' Developer')]
            if job_id == 31:
                fields.append(('city', 'Boston'))
            for key, value in fields:
                result = client.post('/profile/onboarding/answers', json={'question_id': key, 'answer': value})
                assert result.is_success, result.text
            resume = name + ' developed reporting software for small businesses.'
            upload = client.post('/profile/import/resume', files={'file': ('resume.txt', resume, 'text/plain')})
            documents[name] = upload.json()['id']
            prepare(tmp_path, name, job_id)

        for name in ('orchid', 'cedar', 'orchid'):
            other = next(n for n in users if n != name)
            client.cookies.clear()
            client.cookies.update(sessions[name][0])
            client.headers['X-Career-Account'] = sessions[other][1]
            assert client.get('/profile').status_code == 409
            assert client.post('/profile/onboarding/answers', json={}).status_code == 409
            client.headers['X-Career-Account'] = sessions[name][1]
            job_id = users[name]
            for url in ('/profile', '/profile/onboarding', '/finder/criteria', '/finder/backlog',
                        '/apply-deck', f'/apply-deck/{job_id}/detail', f'/documents/{documents[name]}/original'):
                result = client.get(url)
                assert result.is_success, (url, result.text)
                assert name in result.text.lower() and other not in result.text.lower(), (url, result.text[:500])
            detail = client.get(f'/apply-deck/{job_id}/detail').json()
            assert name in detail['letter'].lower()
            assert detail['answers']['first']['value'] == name.title()
            assert client.get(f'/apply-deck/{users[other]}/detail').status_code == 404
            assert client.get(f'/documents/{documents[other]}/original').status_code == 404
            assert users[other] not in client.get('/apply-deck').json()['weekly_review_ids']
            fields = client.get('/profile/onboarding').json()['questions']
            assert bool(next(q for q in fields if q['id'] == 'city')['answer']) == (job_id == 31)
            store = Store(tmp_path / name / 'data')
            assert answer_memory(store, LOCAL_SCOPE)['same-key']['answer'] == name

        assert client.post('/account/logout').is_success
        client.cookies.update(sessions[name][0])
        assert client.get('/profile').status_code == 401
        assert client.post('/account/login', json={'name': name, 'password': 'test-only-' + name}).is_success

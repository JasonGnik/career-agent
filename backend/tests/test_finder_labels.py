"""Labeling deck: yes/no eval labels never queue an application."""
import csv
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from career_agent.api import LOCAL_SCOPE, create_app
from career_agent.finder.backlog import Backlog
from career_agent.finder.criteria import Criteria
from career_agent.finder.labels import evaluate, export_labels, load_batch, report
from career_agent.store import now


@pytest.fixture
def workspace(tmp_path):
    app = create_app(tmp_path)
    example = Path(__file__).parents[1] / 'criteria.example.yaml'
    app.state.store.put(LOCAL_SCOPE, 'settings', 'finder_criteria', {'criteria': Criteria.load(example).model_dump()})
    return TestClient(app), app.state.store


def seed_job(store, job_id, *, overall, company='Co', title='Role', status='new'):
    Backlog(store, LOCAL_SCOPE)
    posting = {
        'company': company, 'title': title, 'location': 'Chicago, IL',
        'url': f'https://jobs.ashbyhq.com/example/{job_id}',
        'employer_url': f'https://jobs.ashbyhq.com/example/{job_id}',
        'description': 'Build with customers.', 'salary': '$100,000',
        'posted_at': '2026-11-01T00:00:00Z', 'employment_type': 'FullTime',
        'remote_status': 'remote', 'ats': 'ashby',
    }
    with store.db() as db:
        db.execute(
            """INSERT INTO finder_jobs
               (id,scope,run_id,canonical_url,company_key,route,posting,created_at,status,overall,note)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (job_id, LOCAL_SCOPE, 'run', posting['url'] + str(job_id), company.lower(), 'freehire_search',
             json.dumps(posting), now(), status, overall, ''),
        )


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fieldnames=['id', 'company', 'title', 'label', 'reason'])
        writer.writeheader()
        writer.writerows(rows)


def test_label_yes_does_not_queue_an_application_or_change_status(workspace):
    client, store = workspace
    seed_job(store, 7, overall=81, company='Kraken', title='FDE', status='skipped')
    write_csv(store.app_path.parent / 'evals' / 'label-set.csv',
              [{'id': 7, 'company': 'Kraken', 'title': 'FDE', 'label': '', 'reason': ''}])
    batch = client.get('/finder/label-batch').json()
    assert batch['total'] == 1 and batch['remaining'] == 1 and batch['jobs'][0]['id'] == 7
    job = batch['jobs'][0]
    assert 'overall' not in job and 'scores' not in job and 'summary' not in job
    assert job['company'] == 'Kraken' and job['title'] == 'FDE'
    reply = client.post('/finder/labels/7', json={'label': 'yes'}).json()
    assert reply == {'id': 7, 'label': 'yes', 'reason': '', 'queued_application': False,
                     'labeled': 1, 'remaining': 0}
    with store.db() as db:
        status, feedback = db.execute('SELECT status, feedback FROM finder_jobs WHERE id=7').fetchone()
        cards = db.execute("SELECT count(*) FROM records WHERE kind='apply_card'").fetchone()[0]
        apps = db.execute("SELECT count(*) FROM records WHERE kind='application'").fetchone()[0]
    assert (status, feedback, cards, apps) == ('skipped', None, 0, 0)
    exported = list(csv.DictReader((store.app_path.parent / 'evals' / 'labels.csv').open()))
    assert exported[0]['id'] == '7' and exported[0]['label'] == 'yes' and exported[0]['finder_score'] == '81.0'


def test_load_shuffles_stably_imports_prefilled_and_eval_reports_disagreements(workspace, monkeypatch):
    client, store = workspace
    for job_id, score, company in ((1, 80, 'HighYes'), (2, 82, 'HighNo'), (3, 40, 'LowYes'), (4, 30, 'LowNo')):
        seed_job(store, job_id, overall=score, company=company, title=company + ' role')
    write_csv(store.app_path.parent / 'evals' / 'label-set.csv', [
        {'id': '1', 'company': 'HighYes', 'title': 'HighYes role', 'label': 'yes', 'reason': 'Finder swipe: yes'},
        {'id': '2', 'company': 'HighNo', 'title': 'HighNo role', 'label': '', 'reason': ''},
        {'id': '3', 'company': 'LowYes', 'title': 'LowYes role', 'label': '', 'reason': ''},
        {'id': '4', 'company': 'LowNo', 'title': 'LowNo role', 'label': '', 'reason': ''},
    ])
    first = load_batch(store, LOCAL_SCOPE, store.app_path.parent / 'evals' / 'label-set.csv', seed=146)
    second = load_batch(store, LOCAL_SCOPE, store.app_path.parent / 'evals' / 'label-set.csv', seed=146)
    assert first['jobs'] == second['jobs'] and first['labeled'] == 1 and first['remaining'] == 3
    assert all('overall' not in job for job in first['jobs'])
    # Only the selected posting is still open.
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '1')
    monkeypatch.setattr('career_agent.deck_freshness.posting_live', lambda client, url: url.endswith('/2'))
    ready = client.post('/finder/jobs/2/feedback', json={'feedback': 'yes'}).json()
    assert ready['status'] == 'saved'
    with store.db() as db:
        assert db.execute("SELECT count(*) FROM records WHERE kind='apply_card'").fetchone()[0] == 1
    # Labeling the same job as no does not add another card or un-save it.
    client.post('/finder/labels/2', json={'label': 'no', 'reason': ''})
    client.post('/finder/labels/3', json={'label': 'yes'})
    client.post('/finder/labels/4', json={'label': 'no'})
    with store.db() as db:
        assert db.execute("SELECT status FROM finder_jobs WHERE id=2").fetchone()[0] == 'saved'
        assert db.execute("SELECT count(*) FROM records WHERE kind='apply_card'").fetchone()[0] == 1
    _, rows = export_labels(store, LOCAL_SCOPE)
    result = evaluate(rows)
    assert result['labeled'] == 4 and result['yes'] == 2 and result['no'] == 2
    assert result['precision'] == 0.5 and result['recall'] == 0.5
    kinds = {row['kind'] for row in result['disagreements']}
    assert kinds == {'finder_yes_human_no', 'finder_no_human_yes'}
    text = report(result)
    assert 'Precision of Finder >= 60 vs your yes: 50.0% (1/2)' in text
    assert 'Recall of your yes at Finder >= 60: 50.0% (1/2)' in text


def test_unknown_job_and_bad_label_are_rejected(workspace):
    client, store = workspace
    seed_job(store, 1, overall=70)
    assert client.post('/finder/labels/1', json={'label': 'maybe'}).status_code == 422
    assert client.post('/finder/labels/99', json={'label': 'yes'}).status_code == 404

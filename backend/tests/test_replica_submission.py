import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs

import pytest
from fastapi.testclient import TestClient

from career_agent.api import create_app, LOCAL_SCOPE
from career_agent.apply_deck import execute_deck
from career_agent.deck_browser import fill_approved
from career_agent.deck_offline import fixture_schema, seed
from career_agent.deck_writing import letter_pdf
from career_agent.finder.backlog import Backlog
from career_agent.store import Store
from test_ats_filler import ROOT, replica, SAVED


@pytest.fixture
def greenhouse():
    posts = []
    html = (ROOT / 'replicas/greenhouse.html').read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            self.wfile.write(html.replace(b'<form>', b'<form method="post">'))

        def do_POST(self):
            posts.append(parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode()))
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            self.wfile.write(b"Example Studio: Application submitted.")

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}/example/jobs/1', posts
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize('live', [False, True], ids=['dry-run-no-post', 'approved-confirmed-once'])
def test_replica_submission(tmp_path, monkeypatch, greenhouse, live):
    url, posts = greenhouse
    root = tmp_path / 'Application data' / 'deck-offline'
    monkeypatch.setenv('CAREER_DATA_DIR', str(root))
    monkeypatch.setenv('CAREER_BROWSER_PROFILE', '1')
    monkeypatch.setenv('CAREER_BROWSER_HEADED', '0')
    monkeypatch.delenv('CAREER_CONFIG_ENV_ONLY', raising=False)
    monkeypatch.delenv('CAREER_ALLOW_SUBMIT', raising=False)
    store = Store(root)
    Backlog(store, LOCAL_SCOPE)
    seed(store, LOCAL_SCOPE)
    pdf = root / 'sample.pdf'
    pdf.write_bytes(letter_pdf('Sample'))
    profile = dict(first_name='Example', last_name='Candidate', email='candidate@example.invalid', resume_pdf=str(pdf))
    (root / 'apply-profile.json').write_text(json.dumps(profile), encoding='utf-8')
    client = TestClient(create_app(root))
    assert client.get('/settings').json()['submit_enabled'] is False
    if live:
        assert client.put('/settings/submission', json={'enabled': True}).json()['submit_enabled'] is True

    _, template, _ = replica('airbnb')

    def schema(posting):
        return fixture_schema(posting).model_copy(update={'fields': template.fields})

    assert client.post('/apply-deck/prepare').json()['queued'] == 1
    card = execute_deck(store, store.claim(), reader=schema)
    assert store.claim() is None and not posts
    snapshot = client.get('/apply-deck/1/detail').json()
    seen = {key: snapshot['answers'][key]['value'] for key in snapshot['review_question_ids']}
    body = dict(action='accept', live=live, version=card['version'], reviewed_answers=seen,
                reviewed_snapshot=snapshot['review_snapshot'],
                edits={'question_70581080': SAVED['question_70581080'], 'question_70612837': '761620134'})
    response = client.post('/apply-deck/1/decision', json=body)
    assert response.status_code == 200, response.text
    assert client.post('/apply-deck/1/decision', json=body).status_code == 409

    def local_fill(_form, *args, verify_schema, **kwargs):
        fresh = verify_schema().model_copy(update={'apply_url': url})
        return fill_approved(fresh, *args, **kwargs)

    result = execute_deck(store, store.claim(), reader=schema, filler=local_fill)
    assert result['status'] == ('submitted' if live else 'dry_run_filled'), result['reason']
    assert result['authorized_submit'] is live
    assert result['submit_clicked'] is live
    assert len(posts) == int(live)
    rows = {row['id']: row for row in result['readback']}
    assert rows['email']['value'] == profile['email']
    assert rows['resume']['sha256']
    assert result['browser']['persistent_profile'] is live
    assert client.get('/apply-deck/activity').json()['totals']['submitted'] == int(live)
    assert client.get(result['screenshot']).content.startswith(b'\x89PNG')
    if live:
        assert posts[0]['question_70581080'] == [SAVED['question_70581080']]
        assert result['evidence']['kind'] == 'browser_confirmation'
        assert result['evidence']['url'] == url

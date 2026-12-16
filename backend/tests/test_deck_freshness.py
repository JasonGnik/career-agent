import httpx
import pytest
from fastapi.testclient import TestClient

from career_agent.api import LOCAL_SCOPE as SCOPE, create_app
from career_agent.apply_deck import decide, execute_deck
from career_agent.ats_drafting import Answer
from career_agent.ats_forms import normalize_form, read_form
from career_agent.ats_schema import parse_posting
from career_agent.deck_freshness import check_queue
from career_agent.deck_offline import fixture_schema, seed


DRW = 'https://job-boards.greenhouse.io/drweng/jobs/8331827'
LANGCHAIN = 'https://jobs.ashbyhq.com/langchain/32c6fe13-76e0-49a2-849d-991014416987/application'
MASHGIN = 'https://jobs.lever.co/mashgin/64f8eaa2-a5a3-4511-a8a2-1e26b39b69ed/apply'
ASSEMBLY = 'https://job-boards.greenhouse.io/assemblyai/jobs/4759840005'
NAME = dict(label='First name', required=True, fields=[dict(name='first_name', type='input_text')])
SQL = dict(label='What is your experience working with SQL, Python, React, and web development frameworks?',
           required=True, fields=[dict(name='question_9317853005', type='textarea')])


@pytest.fixture
def app(tmp_path):
    app = create_app(tmp_path / 'deck-offline')
    seed(app.state.store, SCOPE)
    return app


def review(store, url, form=None):
    posting = parse_posting(url)
    form = form or fixture_schema(posting).model_copy(update={'ats': posting.ats})
    answers = {f.id: Answer(value='Sam', source='job_answer', needs_review=False).model_dump()
               if f.id in ('first_name', 'name', 'first') else Answer().model_dump() for f in form.fields}
    store.put(SCOPE, 'apply_card', 'finder-1', dict(
        finder_id=1, status='ready', version=1, form=form.model_dump(), files={}, hashes={}, answers=answers, letter='',
        job=dict(title='Engineer', company=posting.board, ats=posting.ats, employer_url=url, url=url)))


@pytest.mark.parametrize('url,code,body,outcome', [
    (DRW, 404, {'error': 'Job not found'}, 'closed'),
    (DRW, 429, {}, 'unavailable'),
    (LANGCHAIN, 200, {'data': {'jobPosting': None}}, 'closed'),
    (LANGCHAIN, 200, {'errors': [{'message': 'timeout'}], 'data': {'jobPosting': None}}, 'unavailable'),
])
def test_public_api_closes_only_confirmed_dead_postings(app, monkeypatch, url, code, body, outcome):
    store = app.state.store
    review(store, url)
    calls = []

    def send(client, request, **kwargs):
        calls.append((request.method, str(request.url)))
        return httpx.Response(code, json=body, request=request)

    monkeypatch.setattr(httpx.Client, 'send', send)
    client = TestClient(app)
    response = client.post('/apply-deck/freshness?finder_id=1')
    assert response.json()['results'] == [dict(finder_id=1, outcome=outcome)]
    assert calls == [('POST' if url == LANGCHAIN else 'GET', parse_posting(url).source_url)]
    card = store.get(SCOPE, 'apply_card', 'finder-1')
    if outcome == 'closed':
        assert card['status'] == store.get(SCOPE, 'application', 'finder-1')['status'] == 'closed'
        assert not client.post('/apply-deck/freshness').json()['results']
    else:
        assert card['status'] == 'ready' and card['version'] == 1


def test_removed_sql_answer_is_dropped_and_new_required_question_returns_to_review(app):
    store = app.state.store
    posting = parse_posting(ASSEMBLY)
    payload = dict(id=posting.job_id, title='Engineer', questions=[NAME, SQL])
    review(store, ASSEMBLY, normalize_form(posting, payload))
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=payload))
    payload['questions'] = [NAME]
    assert check_queue(store, SCOPE, transport=transport)['counts'] == {'refreshed': 1}
    card = store.get(SCOPE, 'apply_card', 'finder-1')
    assert card['status'] == 'ready' and card['missing'] == []
    assert set(card['answers']) == {'first_name'} and card['answers']['first_name']['value'] == 'Sam'
    assert check_queue(store, SCOPE, transport=transport)['counts'] == {'unchanged': 1}
    payload['questions'].append(SQL)
    assert check_queue(store, SCOPE, transport=transport)['counts'] == {'needs_you': 1}
    card = store.get(SCOPE, 'apply_card', 'finder-1')
    assert card['status'] == 'needs_you' and card['missing'] == [['question_9317853005']]
    payload['questions'][0] = dict(NAME, label='Reference name')
    assert check_queue(store, SCOPE, transport=transport)['counts'] == {'changed': 1}
    stale = store.get(SCOPE, 'apply_card', 'finder-1')
    assert stale['status'] == 'needs_manual'
    assert stale['answers'] == card['answers']
    pipeline = TestClient(app).get('/apply-deck').json()['pipeline']
    assert next(row for row in pipeline if row['finder_id'] == 1)['can_retry_preparation']


def test_refresh_does_not_overwrite_a_concurrent_skip(app):
    store = app.state.store
    review(store, DRW)

    def skip(request):
        decide(store, SCOPE, 1, version=1, action='reject')
        return httpx.Response(404)

    assert check_queue(store, SCOPE, transport=httpx.MockTransport(skip))['counts'] == {'skipped': 1}
    assert store.get(SCOPE, 'apply_card', 'finder-1')['status'] == 'rejected_by_user'


@pytest.mark.parametrize('required', [True, False])
def test_lever_drift_on_yes_never_invents_answers(app, required):
    store = app.state.store
    posting = parse_posting(MASHGIN)
    payload = dict(id=posting.job_id, text='Engineer', applyUrl=MASHGIN)
    fields = [dict(name='name', type='text', label='Full name', required=True)]
    review(store, MASHGIN, normalize_form(posting, payload, fields))
    decide(store, SCOPE, 1, version=1, action='accept')
    fields.extend([dict(name='multi-targeted-surveys-enabled', type='hidden', label='Configuration', required=False),
                   dict(name='comments', type='textarea', label='Comments', required=required)])

    def fill(form, draft, *args, verify_schema, **kwargs):
        bound = verify_schema()
        if required:
            assert bound is None
            return dict(status='needs_manual', submit_clicked=False)
        assert {f.id for f in bound.fields} == set(draft.answers)
        assert draft.answers['name'].value == 'Sam'
        assert draft.answers['comments'].value is None
        return dict(status='dry_run_filled', submit_clicked=False)

    card = execute_deck(store, store.claim(), reader=lambda p: normalize_form(p, payload, fields), filler=fill)
    assert card['status'] == ('needs_you' if required else 'dry_run_filled')
    assert card['missing'] == ([['comments']] if required else [])
    assert 'multi-targeted-surveys-enabled' in card['answers']


def test_posting_closed_after_approval_stops_before_opening_browser(app):
    store = app.state.store
    review(store, DRW)
    decide(store, SCOPE, 1, version=1, action='accept')
    transport = httpx.MockTransport(lambda request: httpx.Response(404))
    card = execute_deck(store, store.claim(), reader=lambda p: read_form(p, transport=transport))
    assert card['status'] == 'closed' and card['accepted_at'] is None
    assert card['authorized_submit'] is False and not card.get('screenshot')

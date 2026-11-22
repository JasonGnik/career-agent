"""Packet generation, exact attachment selection, and the PR1 refusal path, entirely offline."""
import hashlib
import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from cover_fake import cover_call, cover_response
from career_agent import applying, ats_preparation, packet_writing
from career_agent.api import LOCAL_SCOPE as SCOPE, create_app
from career_agent.application_approvals import approve_application, approval_for, claim_approved_attempt, current_draft
from career_agent.applications import prepare_application
from career_agent.ats_forms import normalize_form
from career_agent.ats_schema import coverage, parse_posting
from career_agent.config import settings
from career_agent.packet_materials import packet_attachments, read_packet, selected_version
from career_agent.profile_facts import import_document
from career_agent.review_packets import BuildPacketRequest, build_packet

RESUME = Path(__file__).parent / 'fixtures/profile/resume.txt'
JOB = 'greenhouse:paper-lantern:203'
ROUTE = '/jobs/' + JOB + '/review-packet'


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '0')
    app = create_app(tmp_path)
    store = app.state.store
    document = import_document(store, SCOPE, RESUME.read_bytes(), RESUME.name, 'resume')
    posting = parse_posting('https://job-boards.greenhouse.io/paper-lantern/jobs/203')
    store.put(SCOPE, 'job', JOB, dict(company='Paper Lantern', title='Tool Tester', url=posting.apply_url, fit_tier='fit',
                                       description='Build internal tools.', requirements=['Python', 'SQL']))
    fields = [('first_name', 'First Name'), ('last_name', 'Last Name'), ('email', 'Email'),
              ('resume', 'Resume'), ('cover_letter', 'Cover Letter'), ('notice', 'Notice period')]
    questions = [dict(label=label, required=name not in ('cover_letter', 'notice'), fields=[
        dict(name=name, type='input_file' if name in ('resume', 'cover_letter') else 'input_text')])
        for name, label in fields]
    form = normalize_form(posting, dict(id=posting.job_id, title='Tool Tester', questions=questions))
    return SimpleNamespace(store=store, client=TestClient(app), form=form, doc=document['id'], posting=posting)


def test_packet_api_persists_exact_contents_and_scopes_capture(workspace):
    w = workspace
    body = {'form': w.form.model_dump(), 'use_model': True}
    assert w.client.post(ROUTE, json=body, headers={'origin': 'https://other.example.test'}).status_code == 403
    assert w.client.get(ROUTE).status_code == 404
    assert w.client.post('/jobs/other/review-packet', json=body).status_code == 404
    assert w.client.post(ROUTE, json={**body, 'scope': 'other'}).status_code == 422
    assert w.client.post(ROUTE, json={'form': {**body['form'], 'title': 'a' * 257000}}).status_code == 422
    assert w.client.post(ROUTE, json={'form': {**body['form'], 'board': 'another'}}).status_code == 409
    result = w.client.post(ROUTE, json=body)
    assert result.status_code == 200, result.text
    packet = result.json()
    assert w.client.get(ROUTE).json() == w.client.post(ROUTE, json={}).json() == packet
    assert packet['draft_version'] == packet['content_hash']
    for name, expected in packet['file_hashes'].items():
        artifact = w.client.get(f"{ROUTE}/{packet['draft_version']}/{name}")
        assert artifact.status_code == 200 and hashlib.sha256(artifact.content).hexdigest() == expected
    assert packet['answers']['email']['value'] == 'taylor@example.test'
    assert packet['answers']['email']['confidence'] >= .8 and packet['answers']['email']['evidence']
    for row in packet['resume']['lines'] + packet['cover_letter']['sentences']:
        for fid in row['fact_ids']:
            assert packet['evidence'][fid]['source_ref'] and packet['evidence'][fid]['quote']
    assert packet['answer_coverage']['field_coverage'] == 1 and packet['criteria']['items'] == []
    assert not read_packet(w.store, 'another-scope', JOB)
    assert selected_version(w.store, SCOPE, JOB) is None
    assert not w.store.runs(SCOPE) and not w.store.all(SCOPE, 'application_approval')


def test_open_packet_index_follows_the_local_head_and_application_state(workspace):
    w = workspace
    w.store.put('another-scope', 'review_packet_head', 'other', {'draft_version': 'other-version'})
    assert w.client.get('/review-packets').json() == []
    packet = build_packet(w.store, SCOPE, JOB, BuildPacketRequest(form=w.form))
    row = {'job_id': JOB, 'packet_version': packet['draft_version'], 'attempt_status': None}
    assert w.client.get('/review-packets').json() == [row]
    app = prepare_application(w.store, SCOPE, JOB, packet_version=packet['draft_version'])
    assert w.client.get('/review-packets').json() == [row]
    assert not w.store.all(SCOPE, 'application_approval')
    w.store.put(SCOPE, 'submission_attempt', app['id'], {'status': 'verification_pending'})
    assert w.client.get('/review-packets').json() == [{**row, 'attempt_status': 'verification_pending'}]
    w.store.put(SCOPE, 'application', app['id'], {**app, 'status': 'submitted'})
    assert w.client.get('/review-packets').json() == []


def test_open_packet_index_honors_tier_and_cited_overlap(workspace):
    w = workspace
    for job_id, tier, evidence in [('legacy', None, []), ('weak', 'stretch', ['a']), ('out', 'out', []),
                                   ('strong', 'stretch', ['a', 'b']), ('fit', 'fit', [])]:
        w.store.put(SCOPE, 'job', job_id, {'fit_tier': tier, 'stretch_evidence': evidence})
        w.store.put(SCOPE, 'review_packet_head', job_id, {'draft_version': 'saved'})
    assert [r['job_id'] for r in w.client.get('/review-packets').json()] == ['fit', 'strong', 'weak']


def test_existing_packet_enters_queue_after_model_backed_tiering(workspace, monkeypatch):
    from career_agent.relevance import Relevance
    w = workspace
    job = w.store.get(SCOPE, 'job', JOB)
    job.pop('fit_tier')
    w.store.put(SCOPE, 'job', JOB, job)
    build_packet(w.store, SCOPE, JOB, BuildPacketRequest(form=w.form))
    assert not w.client.get('/review-packets').json() and w.client.get(ROUTE).status_code == 200
    monkeypatch.setattr('career_agent.review_packets.readiness', lambda **kwargs: {'ready': True})
    monkeypatch.setattr('career_agent.relevance.rate_queue_job', lambda *args: Relevance(tier='fit', score=1, reason='Realistic.'))
    updated = build_packet(w.store, SCOPE, JOB, BuildPacketRequest(form=w.form, use_model=True))
    assert w.client.get('/review-packets').json()[0]['packet_version'] == updated['draft_version']


def test_unsupported_board_shows_unknown_answers(workspace):
    w = workspace
    w.store.put(SCOPE, 'job', 'other', dict(company='Cloud Pencil', title='Analyst',
                url='https://example.test/careers', description='Use SQL for analysis.'))
    packet = w.client.post('/jobs/other/review-packet', json={}).json()
    assert packet['form'] is None and packet['answer_coverage'] is None
    assert packet['answers'] == {} and packet['review_focus'] == 'answers'


def test_refresh_form_replaces_cached_questions_and_offline_failure_stays_visible(workspace, monkeypatch):
    import httpx
    w = workspace
    original = build_packet(w.store, SCOPE, JOB, BuildPacketRequest(form=w.form))
    field = w.form.fields[-1].model_copy(update={'required': True})
    refreshed = w.form.model_copy(update={'fields': [*w.form.fields[:-1], field]})
    monkeypatch.setattr('career_agent.review_packets.read_form', lambda _: refreshed)
    response = w.client.post(ROUTE, json={'refresh_form': True}).json()
    assert response['draft_version'] != original['draft_version']
    assert response['review_focus'] == 'answers' and response['answers']['notice']['required']

    def unavailable(_):
        raise httpx.ConnectError('Offline')

    monkeypatch.setattr('career_agent.review_packets.read_form', unavailable)
    packet = w.client.post(ROUTE, json={'refresh_form': True}).json()
    assert packet['form'] is None and packet['review_focus'] == 'answers'
    assert w.client.post('/applications/prepare', json={'job_id': JOB, 'packet_version': packet['draft_version']}).status_code == 409
    assert not w.store.all(SCOPE, 'application')


def prepare_employer(w, monkeypatch):
    """Only browser I/O is simulated. Worker, draft, attachment resolution and approval reads are real."""
    page = MagicMock(url=w.form.apply_url)
    page.inner_text.return_value = 'Paper Lantern Application'
    page.evaluate.side_effect = lambda expr: 'Paper Lantern' if 'innerText' in expr else False
    context = MagicMock(pages=[page])
    browser = SimpleNamespace(contexts=[context])
    chromium = SimpleNamespace(connect_over_cdp=lambda *a, **kw: browser)
    monkeypatch.setattr('playwright.sync_api.sync_playwright', lambda: nullcontext(SimpleNamespace(chromium=chromium)))
    monkeypatch.setattr(applying, '_connection', lambda root: dict(mode='headless', endpoint='offline', pid=73))
    monkeypatch.setattr(applying, 'read_form', lambda posting: w.form)
    observation = dict(url=page.url, title=w.form.title, text='Paper Lantern Application',
                       validation_errors=[], pending_uploads=0, missing_required=[], controls=[
                           dict(index=0, tag='button', type='submit', label='Submit application',
                                required=False, disabled=False)])
    monkeypatch.setattr(ats_preparation, 'inspect_application', lambda *args: observation)
    fields, uploaded = [], {}

    def mock_fill(_, form, draft, files, *, file_hashes):
        verified = {}
        for f in form.fields:
            answer = draft.answers[f.id].value
            if answer is None:
                continue
            raw, sha = answer, None
            if f.file_upload:
                raw = [files[answer].name]
                sha = hashlib.sha256(files[answer].read_bytes()).hexdigest()
                assert sha == file_hashes[answer]
                uploaded[answer] = files[answer]
            fields.append(dict(id=f.id, index=len(fields), label=f.label, name=f.name, type=f.type,
                               value=str(raw), raw_value=raw, sha256=sha))
            verified[f.id] = raw
        return dict(verified_values=verified, selector_handoffs=[], failures={}, missing_required=[],
                    **coverage(form.fields, set(verified)))

    monkeypatch.setattr(ats_preparation, 'fill_fields', mock_fill)
    monkeypatch.setattr(ats_preparation, 'readback', lambda *args: fields)
    run = applying.execute_application(w.store, SCOPE, JOB)
    assert run['report']['status'] == 'ready_for_review', run['report']
    app_id = prepare_application(w.store, SCOPE, JOB)['id']
    return app_id, current_draft(w.store, SCOPE, JOB, app_id), uploaded


@pytest.mark.parametrize('change', ['resume', 'cover_letter', 'answers'])
def test_selected_packet_and_approval_pin_every_section(workspace, monkeypatch, change):
    w = workspace
    opts = BuildPacketRequest(form=w.form, resume_format='docx')
    packet = build_packet(w.store, SCOPE, JOB, opts, cover_call=cover_call)
    selected = w.client.post('/applications/prepare', json={'job_id': JOB, 'packet_version': packet['draft_version']})
    assert selected.status_code == 200, selected.text
    app_id, draft, files = prepare_employer(w, monkeypatch)
    assert files['resume'].name == 'resume.docx' and files['cover_letter'].name == 'cover-letter.pdf'
    assert draft['ats_packet']['file_hashes']['resume'] == packet['file_hashes']['resume.docx']
    assert draft['packet_letter_text'] == packet['cover_letter']['text']
    assert draft['ats_packet']['packet_version'] == packet['draft_version']
    approved = draft['draft_version']
    approve_application(w.store, SCOPE, JOB, app_id, approved, 'test reviewer')
    assert approval_for(w.store, SCOPE, draft)
    replacement = {'cover_call': cover_call}
    if change == 'cover_letter':
        def changed_letter(step, ctx):
            raw = cover_call(step, ctx)
            if step.name == 'write_cover_letter':
                raw['paragraphs'][-1]['sentences'][0]['text'] = 'Thank you for your consideration.'
            return raw
        replacement['cover_call'] = changed_letter
    elif change == 'resume':
        def rewrite(step, ctx):
            if step.name == 'map_requirements':
                return {'requirements': []}
            if step.name == 'check_atomic_claims':
                return {'claims': [dict(text='Used Python for testing.', verdict='supported', types=['tool'],
                                        reason='Recorded.', fact_ids=[ctx['cited_facts'][0]['id']])]}
            bullet = next(line for line in ctx['base_lines'] if line['text'].startswith('Used Python'))
            return {'edits': [{'old_index': bullet['old_index'], 'fact_ids': bullet['fact_ids'],
                               'after': bullet['text'].replace('Used', 'Utilized', 1)}], 'ordering': []}
        replacement['resume_call'] = rewrite
    else:
        w.store.put(SCOPE, 'job_answers', JOB, {'answers': {'Notice period': 'Two weeks'}})
    new = build_packet(w.store, SCOPE, JOB, opts, **replacement)
    assert new[change] != packet[change]
    assert new['draft_version'] != packet['draft_version']
    assert selected_version(w.store, SCOPE, JOB) is None
    assert w.client.post('/applications/prepare', json={'job_id': JOB, 'packet_version': packet['draft_version']}).status_code == 409
    assert current_draft(w.store, SCOPE, JOB, app_id) is None
    assert not claim_approved_attempt(w.store, SCOPE, JOB, app_id, approved)
    with pytest.raises(ValueError, match='current human approval'):
        applying.submit_approved_application(w.store, SCOPE, JOB, app_id, approved)
    w.client.post('/applications/prepare', json={'job_id': JOB, 'packet_version': new['draft_version']}).raise_for_status()
    _, new_review, _ = prepare_employer(w, monkeypatch)
    assert approved != new_review['draft_version']
    assert not approval_for(w.store, SCOPE, new_review)
    with pytest.raises(ValueError, match='current human approval'):
        applying.submit_approved_application(w.store, SCOPE, JOB, app_id, new_review['draft_version'])
    assert not w.store.all(SCOPE, 'submission_attempt')


@pytest.mark.parametrize('changed_file', ['tailored', 'original'])
def test_file_mutation_invalidates_selected_packet_while_unselected_uses_original(workspace, monkeypatch, changed_file):
    w = workspace
    packet = build_packet(w.store, SCOPE, JOB, BuildPacketRequest(form=w.form))
    app_id, original_review, files = prepare_employer(w, monkeypatch)
    assert files['resume'].name.endswith('.txt') and set(files) == {'resume'}
    original = files['resume']
    assert original_review['ats_packet']['resume_sha256'] == packet['source_resume_sha256']
    w.client.post('/applications/prepare', json={'job_id': JOB, 'packet_version': packet['draft_version']}).raise_for_status()
    assert current_draft(w.store, SCOPE, JOB, app_id) is None
    _, review, files = prepare_employer(w, monkeypatch)
    assert review['ats_packet']['file_hashes']['resume'] == packet['file_hashes']['resume.pdf']
    changed = files['resume'] if changed_file == 'tailored' else original
    changed.write_bytes(b'different bytes under same filename')
    assert current_draft(w.store, SCOPE, JOB, app_id) is None
    doc = w.store.get(SCOPE, 'document', w.doc)
    with pytest.raises(ValueError, match='attachment changed|Original resume changed'):
        packet_attachments(w.store, SCOPE, packet, doc)


def test_mid_build_input_change_preserves_last_complete_packet(workspace):
    w = workspace
    opts = BuildPacketRequest(form=w.form)
    initial = build_packet(w.store, SCOPE, JOB, opts)

    def concurrent_correction(*_):
        w.store.put(SCOPE, 'job_answers', JOB, {'answers': {'Notice period': 'Next month'}})
        return {'edits': []}

    with pytest.raises(ValueError, match='changed during preparation'):
        build_packet(w.store, SCOPE, JOB, opts, resume_call=concurrent_correction)
    assert read_packet(w.store, SCOPE, JOB) == initial
    response = w.client.post('/applications/prepare', json={'job_id': JOB, 'packet_version': initial['draft_version']})
    assert response.status_code == 409 and not w.store.all(SCOPE, 'application')


@pytest.mark.parametrize('truncated', [False, True])
def test_live_adapter_uses_writing_provider_and_a_single_budget_run(workspace, monkeypatch, truncated):
    w = workspace
    for key in ('CAREER_TAILOR_MODEL', 'CAREER_COVER_MODEL'):
        monkeypatch.setenv(key, '')
    monkeypatch.setenv('CAREER_OPPORTUNITY_MODEL', 'discovery-test')
    monkeypatch.setenv('CAREER_WRITING_MODEL', '')
    assert settings()['CAREER_COVER_MODEL'] == 'claude-haiku-5-5'
    monkeypatch.setenv('CAREER_WRITING_MODEL', 'writing-test')
    monkeypatch.setenv('CAREER_COVER_MODEL', 'letter-test')
    assert settings()['CAREER_TAILOR_MODEL'] == 'claude-haiku-5-5' and settings()['CAREER_COVER_MODEL'] == 'letter-test'
    calls = []

    class FakeProvider:
        def __init__(self, store, scope, run_id, *, search_required, model_key, model=None):
            assert not search_required
            calls.append((run_id, model or model_key))

        def generate(self, messages, tools, system, *, stage, output_limit):
            assert 'untrusted' in system
            tool, = tools
            data = {'edits': []}
            if tool['name'] == 'map_requirements':
                data = {'requirements': []}
            if tool['name'] == 'propose_resume_edits':
                data['ordering'] = []
            if tool['name'] == 'extract_posting_rubric':
                data = dict(must=[dict(name='Internal tools', quote='internal tools')], nice=[], term=[])
            elif tool['name'] == 'grade_document_rubric':
                context = json.loads(messages[0]['content'])
                data = dict(items=[dict(id=item['id'], points=0, verdict='Missing.', evidence='none', fact_ids=[])
                                   for item in context['items']])
            elif tool['name'] == 'check_atomic_claims' and not (ctx := json.loads(messages[0]['content'])).get('cover_letter'):
                data = dict(claims=[dict(text=ctx['line'], fact_ids=[f['id'] for f in ctx['cited_facts']],
                                         types=['plain'], verdict='supported', reason='Displayed facts.')])
            elif tool['name'] not in ('map_requirements', 'propose_resume_edits') and not truncated:
                data = cover_response(tool['name'], json.loads(messages[0]['content']))
            if truncated:
                return SimpleNamespace(stop_reason='max_tokens', blocks=[])
            return SimpleNamespace(stop_reason='tool_use', blocks=[
                dict(type='tool_use', name=tool['name'], id='offline', input=data)])

    monkeypatch.setattr(packet_writing, 'readiness', lambda **kwargs: {'ready': True})
    monkeypatch.setattr('career_agent.claim_checker.AnthropicProvider', FakeProvider)
    monkeypatch.setattr('career_agent.live_eval.finder.AnthropicProvider', FakeProvider)
    packet = build_packet(w.store, SCOPE, JOB, BuildPacketRequest(form=w.form, use_model=True))
    gate = packet['resume']['gate']
    assert gate['selected'] == 'base' and packet['resume']['flags'][0] == gate['message']
    assert gate['status'] == ('incomplete' if truncated else 'complete')
    assert bool(packet['cover_letter']['sentences']) != truncated
    assert {key for _, key in calls} == ({'claude-haiku-5-5'} if truncated else
                                        {'CAREER_TAILOR_MODEL', 'CAREER_COVER_MODEL', 'CAREER_CHECK_MODEL', 'claude-haiku-5-5'})
    assert len({rid for rid, key in calls}) == 1
    assert w.store.get_run(SCOPE, calls[0][0])['status'] == 'completed'
    events = w.store.events(SCOPE, calls[0][0])
    assert any(e['kind'] == 'resume_gate' and e['payload']['status'] == gate['status'] for e in events)
    events = [e for e in events if e['kind'] not in ('eval_unit', 'resume_gate') and
              e['payload'].get('stage') != 'resume_gate']
    if truncated:
        assert [e['kind'] for e in events] == ['invalid_structured_response'] * 2
        assert all('max_tokens' in e['payload']['reason'] for e in events)
    else:
        assert [e['kind'] for e in events] == ['tool_started'] * 7
    state = w.client.get('/state').json()
    assert not state['runs'][0]['stale'] and not state['writing_runs']


def test_required_but_omitted_letter_never_becomes_an_attachment(workspace):
    w = workspace
    form = w.form.model_copy(update={'fields': [f.model_copy(update={'required': True}) if f.name == 'cover_letter'
                                                else f for f in w.form.fields]})
    packet = build_packet(w.store, SCOPE, JOB, BuildPacketRequest(form=form, include_cover_letter=False))
    assert packet['review_focus'] == 'cover_letter' and packet['cover_letter']['flags']
    assert packet['answers']['cover_letter']['value'] is None
    assert set(packet['file_hashes']) == {'resume.docx', 'resume.pdf'}
    assert w.client.get(f"{ROUTE}/{packet['draft_version']}/cover-letter.pdf").status_code == 404

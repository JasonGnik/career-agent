import json
from contextlib import contextmanager
from pathlib import Path
from runpy import run_path

import pytest

from career_agent.apply_deck import KIND, app_id, deck
from career_agent.ats_drafting import Answer
from career_agent.ats_schema import FormField, parse_posting
from career_agent.deck_intake import manual_materials
from career_agent.deck_offline import fixture_schema, seed
from career_agent.deck_writing import write_materials
from career_agent.finder.backlog import Backlog
from career_agent.provider_retry import queue_existing_drafts
from career_agent.store import Store
from career_agent.worker import tick

SCOPE = 'local-candidate'
SCRIPT = Path(__file__).resolve().parents[2] / 'scripts/draft_deck_answers.py'
PROMPT = 'Describe a project you are proud of.'
DRAFT = 'I built a reporting tool.'


@pytest.fixture
def workspace(tmp_path, monkeypatch, checked_writing_only):
    root = tmp_path / 'deck-offline'
    store = Store(root)
    Backlog(store, SCOPE)
    seed(store, SCOPE)
    checked_writing_only(store)
    monkeypatch.setenv('CAREER_DATA_DIR', str(root))
    job = dict(company='Example Studio', title='Engineer', url='https://job-boards.greenhouse.io/example/jobs/1',
               description='Build reporting software.')
    form = fixture_schema(parse_posting(job['url']))
    form.fields.extend(FormField(id=key, name=key, label=label, type='textarea', raw_type='textarea', required=True)
                       for key, label in [('draft', PROMPT), ('edited', 'Describe your experience.'),
                                          ('cleared', 'Why Example Studio?')])
    answers = {f.id: Answer().model_dump() for f in form.fields}
    answers['edited'] = Answer(value='Keep this edit.', source='job_answer', needs_review=False).model_dump()
    answers['cleared'] = Answer(value=None, source='job_answer', needs_review=False).model_dump()
    for finder_id, status in enumerate(['ready', 'needs_manual', 'submitted', 'ready', 'rejected_by_user'], 1):
        store.put(SCOPE, KIND, app_id(finder_id), dict(finder_id=finder_id, status=status, version=1,
                  job=job, form=form.model_dump(), answers=answers))
    store.put(SCOPE, 'application', app_id(4), {'status': 'interview', 'submitted_at': '2026-01-01'})
    monkeypatch.setattr('career_agent.config.readiness', lambda **_: {'ready': True})
    monkeypatch.setattr('career_agent.apply_deck.readiness', lambda **_: {'ready': True})
    return store


def test_backfill_previews_then_drafts_only_unanswered_questions_once(workspace, monkeypatch, capsys):
    store = workspace
    calls = []

    @contextmanager
    def grounded_run(*args, **kwargs):
        calls.append(args[2]['id'])
        yield None

    def write_materials(call, job, facts, questions, **kwargs):
        return '', {q.id: Answer(value=DRAFT, source='model draft') for q in questions}, [], []

    monkeypatch.setattr('career_agent.apply_deck.grounded_run', grounded_run)
    monkeypatch.setattr('career_agent.apply_deck.write_materials', write_materials)
    main = run_path(str(SCRIPT))['main']
    before = store.all(SCOPE, KIND)
    root = store.app_path.parent
    files = {p.name: p.read_bytes() for p in root.iterdir()}
    main(['--dry-run'])
    assert {p.name: p.read_bytes() for p in root.iterdir()} == files
    preview = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert preview == dict(dry_run=True, cards=2, draftable=2, drafted=0, unavailable=0)
    assert not calls and store.all(SCOPE, KIND) == before
    assert [item['finder_id'] for item in deck(store, SCOPE)['pipeline'] if item.get('draft_pending')] == [2]

    main([])
    after = store.all(SCOPE, KIND)
    assert calls == ['finder-1', 'finder-2']
    for original, updated in zip(before, after, strict=True):
        if original['finder_id'] in (1, 2):
            assert updated['answers']['draft']['value'] == DRAFT
            assert updated['answers'] == {**original['answers'], 'draft': updated['answers']['draft']}
        else:
            assert updated == original
    manual = store.get(SCOPE, KIND, app_id(2))
    assert manual['status'] == 'needs_manual'
    assert ['first'] in manual['missing']
    assert not any(item.get('draft_pending') for item in deck(store, SCOPE)['pipeline'])
    assert manual_materials(store, SCOPE, manual)['answers'][PROMPT] == DRAFT
    main([])
    assert calls == ['finder-1', 'finder-2']
    assert store.all(SCOPE, KIND) == after


def test_backfill_filters_skipped_jobs_and_retries_provider_errors_only(workspace, monkeypatch, capsys):
    store = workspace
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET status='skipped' WHERE id=1")
    main = run_path(str(SCRIPT))['main']
    main(['--dry-run', '--finder-id', '1'])
    assert json.loads(capsys.readouterr().out)['draftable'] == 0
    attempts = []

    def write_materials(*args, **kwargs):
        attempts.append(1)
        if len(attempts) == 1:
            raise TimeoutError()
        return '', {}, [dict(target='draft', text='', review_issue='No project dates in the profile.')], []

    @contextmanager
    def grounded_run(*args, **kwargs):
        yield None

    monkeypatch.setattr('career_agent.apply_deck.grounded_run', grounded_run)
    monkeypatch.setattr('career_agent.apply_deck.write_materials', write_materials)
    for _ in range(3):
        main(['--finder-id', '2'])
    assert len(attempts) == 2
    answer = store.get(SCOPE, KIND, app_id(2))['answers']['draft']
    assert answer['value'] is None and 'No project dates in the profile.' in answer['reason']


def test_worker_drafts_existing_cards_without_browser_requests(workspace, monkeypatch):
    store = workspace
    drafted = []

    @contextmanager
    def grounded_run(*args, **kwargs):
        drafted.append(args[2]['id'])
        yield None

    def write_materials(call, job, facts, questions, **kwargs):
        return '', {q.id: Answer(value=DRAFT, source='model draft') for q in questions}, [], []

    monkeypatch.setattr('career_agent.apply_deck.grounded_run', grounded_run)
    monkeypatch.setattr('career_agent.apply_deck.write_materials', write_materials)
    queue_existing_drafts(store)
    queue_existing_drafts(store)
    assert not drafted
    assert tick(store)[0] and tick(store)[0]
    queue_existing_drafts(store)
    assert not tick(store)[0]
    assert set(drafted) == {'finder-1', 'finder-2'} and len(drafted) == 2
    assert store.get(SCOPE, KIND, app_id(1))['answers']['draft']['value'] == DRAFT
    assert store.get(SCOPE, KIND, app_id(1))['answers']['edited']['value'] == 'Keep this edit.'
    assert not store.get(SCOPE, KIND, app_id(4))['answers']['draft']['value']


def test_checked_draft_cannot_substitute_project_work_for_teaching():
    field = FormField(id='example', name='example', type='textarea', raw_type='textarea', required=True,
                      label='Tell us about a time you taught someone how to do something and it clicked.')
    fact = dict(id='project', key='experience.example.bullet', value='Led a reporting rollout.',
                quote='Led a reporting rollout and coordinated user acceptance testing.')

    def call(step, context):
        if step.name == 'draft_apply_answers':
            return {'responses': [{'field_id': field.id, 'answer': {
                'text': 'I led a reporting rollout. I coordinated user acceptance testing.', 'fact_ids': [fact['id']]}}]}
        assert step.name == 'check_apply_card'
        assert 'do not describe what' in context['units'][0]['local_issue']
        return {'supported_indices': [0]}

    _, answers, citations, _ = write_materials(
        call, {'company': 'Example Studio', 'title': 'Analyst', 'description': 'Build reporting tools.'},
        [fact], [field], include_letter=False)
    assert not answers
    assert citations[0]['review_issue'] == 'The cited facts do not describe what the applicant taught a learner.'

import json
import pytest
from career_agent.store import Store
from career_agent.providers import ModelReply, BudgetStop
from career_agent.writing import execute_writing, validate_drafts
from career_agent.writing_store import (save_material, list_materials, material_versions,
    writing_snapshot, enqueue_writing, material_sources_snapshot, document_source, writing_evidence)

RESUME = 'Jane Example\njane@example.test\nProject Coordinator\nAcme — 2023–2025\nLed customer onboarding for 12 implementation projects.\nCreated workflow documentation and trained customer teams.'
JOB = {'id': 'observed:1', 'title': 'Implementation Coordinator', 'company': 'Example Systems',
       'description': 'Coordinate implementation projects, customer onboarding and documentation. Train customer teams.',
       'url': 'https://example.test/jobs/1', 'availability': 'page_checked'}


def setup(tmp_path):
    store = Store(tmp_path)
    store.put('one', 'document', 'resume', {'name': 'resume.txt', 'text': RESUME})
    return store


def candidate_cite(snapshot, quote='Led customer onboarding for 12 implementation projects.'):
    return {'source_id': snapshot['resume_base']['source_id'], 'quote': quote}


def no_change(**extra):
    return {'summary': 'The resume already highlights implementation work.', **extra}


def letter_submission(snapshot):
    return no_change(cover_letter_paragraphs=[{'basis': 'candidate',
        'text': 'I led customer onboarding for 12 implementation projects.', 'citations': [candidate_cite(snapshot)]}])


class Model:
    def __init__(self, actions): self.actions, self.calls = iter(actions), 0
    def generate(self, messages, tools, system, **kwargs):
        self.calls += 1
        assert kwargs['stage'] == 'application_writing'
        assert all(t['name'] not in ('apply', 'message', 'search_jobs') for t in tools)
        action = next(self.actions)
        if isinstance(action, Exception): raise action
        name, args = action
        return ModelReply([{'type': 'tool_use', 'id': str(self.calls), 'name': name, 'input': args}], call_id=f'call-{self.calls}')


def test_immutable_material_revisions_and_conflicting_edit(tmp_path):
    store = setup(tmp_path)
    one = save_material(store, 'one', 'resume_variant', 'Implementation', RESUME, 'Implementation')
    two = save_material(store, 'one', 'resume_variant', 'Implementation', RESUME + '\nUser correction.',
                        'Implementation', one['id'], expected_version=1)
    assert two['id'] == one['id'] and two['version'] == 2
    assert two['revision_id'] != one['revision_id']
    versions = material_versions(store, 'one', one['id'])
    assert versions[-1]['text'] == RESUME and len(versions) == 2
    with pytest.raises(ValueError, match='reload'):
        save_material(store, 'one', 'resume_variant', 'Old', RESUME, material_id=one['id'], expected_version=1)
    with pytest.raises(ValueError, match='scope'):
        save_material(store, 'other', 'resume_variant', 'Old', RESUME, material_id=one['id'], expected_version=2)
    assert list_materials(store, 'other') == []


def test_material_noop_does_not_create_version(tmp_path):
    store = setup(tmp_path)
    row = save_material(store, 'one', 'cover_letter_base', 'Base', 'Dear team,\nI value clear and factual application writing.')
    again = save_material(store, 'one', row['kind'], row['name'], row['text'], material_id=row['id'], expected_version=1)
    assert again['revision_id'] == row['revision_id'] and len(material_versions(store, 'one', row['id'])) == 1


def test_queue_is_idempotent_and_frozen_inputs_survive_edits(tmp_path):
    store = setup(tmp_path)
    base = save_material(store, 'one', 'resume_variant', 'Implementation', RESUME, 'Implementation')
    frozen = material_sources_snapshot(store, 'one')
    rid = enqueue_writing(store, 'one', JOB, source_snapshot=frozen)
    save_material(store, 'one', base['kind'], base['name'], RESUME + '\nNew user edit.',
                  base['role_family'], base['id'], 1)
    assert enqueue_writing(store, 'one', JOB, source_snapshot=frozen) == rid
    assert enqueue_writing(store, 'one', {**JOB, 'source_observed_at': 'later'}, source_snapshot=frozen) == rid
    assert enqueue_writing(store, 'one', JOB, create=False) is None
    new = enqueue_writing(store, 'one', JOB)
    assert new != rid
    old = next(r for r in store.runs('one') if r['id'] == rid)
    assert old['snapshot']['resume_base']['text'] == RESUME


def test_role_family_default_and_wrong_kind_are_explicit(tmp_path):
    store = setup(tmp_path)
    selected = save_material(store, 'one', 'resume_variant', 'Implementation', RESUME, 'Implementation')
    save_material(store, 'one', 'resume_variant', 'Sales', RESUME, 'Sales')
    letter = save_material(store, 'one', 'cover_letter_base', 'Letter', 'Dear team,\nThank you for reviewing my application.')
    snap = writing_snapshot(store, 'one', JOB)
    assert snap['resume_base']['material_id'] == selected['id']
    assert snap['cover_letter_base']['material_id'] == letter['id']
    with pytest.raises(ValueError, match='wrong kind'):
        writing_snapshot(store, 'one', JOB, resume_variant_id=letter['id'])


def test_no_resume_change_and_generated_cover_have_reviewable_evidence(tmp_path):
    store = setup(tmp_path)
    snap = writing_snapshot(store, 'one', JOB)
    result = validate_drafts(letter_submission(snap), snap)
    assert result['resume_text'] == RESUME and result['no_resume_changes']
    assert 'Implementation Coordinator position at Example Systems' in result['cover_letter_text']
    assert result['citations'][0]['source_kind'] == 'uploaded_resume'
    assert result['review_required'] is True
    assert result['grounding'] == 'source_quotes_checked_semantics_need_review'


def test_existing_cover_base_is_preserved_and_full_replacement_not_allowed(tmp_path):
    store = setup(tmp_path)
    letter = 'Dear team,\n\nI led customer onboarding for 12 implementation projects.\n\nKind regards, Jane'
    save_material(store, 'one', 'cover_letter_base', 'Base', letter)
    snap = writing_snapshot(store, 'one', JOB)
    result = validate_drafts(no_change(), snap)
    assert result['cover_letter_text'] == letter
    with pytest.raises(ValueError, match='targeted edits'):
        validate_drafts(letter_submission(snap), snap)


def test_resume_edits_need_unique_base_span_and_supported_numbers(tmp_path):
    snap = writing_snapshot(setup(tmp_path), 'one', JOB, include_cover_letter=False)
    before = 'Led customer onboarding for 12 implementation projects.'
    edit = {'before': before, 'after': 'Led onboarding across 12 implementation projects.', 'reason': 'Emphasize implementation.', 'citations': [candidate_cite(snap)]}
    result = validate_drafts(no_change(resume_edits=[edit]), snap)
    assert edit['after'] in result['resume_text'] and result['base_resume_text'] == RESUME
    assert result['changes'][0]['before'] == before and result['diffs']['resume']
    with pytest.raises(ValueError, match='numbers'):
        validate_drafts(no_change(resume_edits=[{**edit, 'after': edit['after'].replace('12', '120')}]), snap)
    with pytest.raises(ValueError, match='exactly once'):
        validate_drafts(no_change(resume_edits=[{**edit, 'before': 'A made-up original line.'}]), snap)
    with pytest.raises(ValueError, match='Overlapping'):
        validate_drafts(no_change(resume_edits=[edit, edit]), snap)


def test_company_or_job_evidence_cannot_become_candidate_experience(tmp_path):
    store = setup(tmp_path)
    company = {'job_id': JOB['id'], 'company': JOB['company'], 'findings': [{'citations': [{'source_id': 'source1', 'quote': 'Example Systems serves 200 customers.', 'url': 'https://example.test'}]}]}
    snap = writing_snapshot(store, 'one', JOB, company_report=company)
    company_sid = snap['company_evidence_ids'][0]
    edit = {'before': 'Led customer onboarding for 12 implementation projects.', 'after': 'I served 200 customers.',
            'reason': 'Invented transfer from employer to candidate.', 'citations': [{'source_id': company_sid, 'quote': 'Example Systems serves 200 customers.'}]}
    with pytest.raises(ValueError, match='candidate evidence'):
        validate_drafts(no_change(resume_edits=[edit]), snap)
    with pytest.raises(ValueError, match='first-person'):
        validate_drafts(no_change(cover_letter_paragraphs=[letter_submission(snap)['cover_letter_paragraphs'][0],
            {'text': 'I served 200 customers.', 'basis': 'company', 'citations': edit['citations']}]), snap)
    different = writing_snapshot(store, 'one', JOB, company_report={**company, 'company': 'Namesake'})
    assert not different['company_evidence_ids']


def test_cover_disabled_and_missing_candidate_sources(tmp_path):
    store = setup(tmp_path)
    snap = writing_snapshot(store, 'one', JOB, include_cover_letter=False)
    assert validate_drafts(no_change(), snap)['cover_letter_text'] is None
    with pytest.raises(ValueError, match='disabled'):
        validate_drafts(letter_submission(snap), snap)
    with pytest.raises(ValueError, match='Upload'):
        writing_snapshot(store, 'other', JOB)


def test_execution_traces_and_scoped_episode_no_base_mutation(tmp_path):
    store = setup(tmp_path)
    rid = enqueue_writing(store, 'one', JOB)
    run = store.claim()
    model = Model([('load_skill', {}), ('submit_drafts', letter_submission(run['payload']['snapshot']))])
    execute_writing(store, run, model)
    result = store.runs('one')[0]
    assert result['id'] == rid and result['status'] == 'completed'
    assert result['writing_report']['review_required'] and model.calls == 2
    assert store.get('one', 'document', 'resume')['text'] == RESUME
    assert store.episodes('one', 'writing') and not store.episodes('one', 'opportunity')
    kinds = {e['kind'] for e in store.events('one', rid)}
    assert {'context', 'retrieval_gate', 'skill_loaded', 'model_turn', 'tool_started', 'tool_result', 'writing_report', 'evaluation', 'run_finished'} <= kinds


def test_invalid_draft_gets_one_repair_then_partial(tmp_path):
    store = setup(tmp_path)
    enqueue_writing(store, 'one', JOB)
    model = Model([('submit_drafts', no_change()), ('submit_drafts', no_change())])
    execute_writing(store, store.claim(), model)
    assert model.calls == 2
    assert store.runs('one')[0]['status'] == 'partial'
    assert store.runs('one')[0]['writing_report'] is None


def test_one_correction_can_complete_without_losing_base(tmp_path):
    store = setup(tmp_path)
    enqueue_writing(store, 'one', JOB)
    run = store.claim()
    model = Model([('submit_drafts', no_change()), ('submit_drafts', letter_submission(run['payload']['snapshot']))])
    execute_writing(store, run, model)
    assert model.calls == 2 and store.runs('one')[0]['status'] == 'completed'


def test_budget_stop_does_not_replay_or_claim_draft_ready(tmp_path):
    store = setup(tmp_path)
    enqueue_writing(store, 'one', JOB)
    model = Model([BudgetStop('No budget')])
    execute_writing(store, store.claim(), model)
    result = store.runs('one')[0]
    assert result['status'] == 'partial' and result['stop_reason'] == 'budget_or_accounting_limit'
    assert model.calls == 1 and result['writing_report'] is None


def test_saved_draft_checkpoint_resumes_without_model_call(tmp_path):
    store = setup(tmp_path)
    rid = enqueue_writing(store, 'one', JOB)
    original = store.claim()
    report = validate_drafts(letter_submission(original['payload']['snapshot']), original['payload']['snapshot'])
    store.finish('one', rid, 'running', {'writing_report': report})
    store.recover()
    persisted = store.runs('one')[0]
    run = {'scope': 'one', 'id': rid, 'payload': persisted}
    model = Model([])
    execute_writing(store, run, model)
    result = store.runs('one')[0]
    assert model.calls == 0 and result['status'] == 'completed'
    assert result['writing_report'] == report and result['stop_reason'] == 'checkpoint_recovered'


@pytest.mark.parametrize('has_checkpoint', [False, True])
def test_job_blocked_after_queue_stops_before_provider_and_preserves_artifact(tmp_path, monkeypatch, has_checkpoint):
    store = setup(tmp_path)
    rid = enqueue_writing(store, 'one', JOB)
    run = store.claim()
    report = None
    if has_checkpoint:
        report = validate_drafts(letter_submission(run['payload']['snapshot']), run['payload']['snapshot'])
        store.finish('one', rid, 'running', {'writing_report': report})
        run['payload']['writing_report'] = report
    # The immutable snapshot is still unblocked; a newer source review must win.
    store.put('one', 'job', JOB['id'], {**JOB, 'review_status': 'blocked'})
    def no_provider(*args, **kwargs):
        pytest.fail('Blocked source must not create a provider or spend money')
    monkeypatch.setattr('career_agent.writing.AnthropicProvider', no_provider)
    execute_writing(store, run)
    result = store.runs('one')[0]
    assert result['status'] == 'partial' and result['stop_reason'] == 'source_quality_blocked'
    assert result['review_status'] == 'blocked' and result['review_reason']
    assert result['writing_report'] == report
    assert result['evaluation']['source_quality'] == 'blocked'
    assert result['evaluation']['source_quotes'] == 'not_evaluated'
    assert store.run_cost('one', rid)['charges'] == []
    kinds = {e['kind'] for e in store.events('one', rid)}
    assert 'source_quality_blocked' in kinds
    assert not {'model_turn', 'checkpoint_reused'} & kinds


def test_fragmented_pdf_whitespace_normalization_preserves_tokens_and_original(tmp_path):
    store = setup(tmp_path)
    raw = '\n \n'.join(RESUME.split())
    # Enough fragments to reproduce PDF one-word-per-line extraction.
    raw += '\n \n' + '\n \n'.join(('Created workflow documentation and trained customer teams. ' * 4).split())
    source = document_source({'id': 'pdf', 'name': 'resume.pdf', 'text': raw})
    assert source['normalization'] == 'whitespace_layout_v1'
    assert source['text'].split() == raw.split()
    assert len(source['text'].splitlines()) < len(raw.splitlines())
    material = save_material(store, 'one', 'resume_variant', 'My formatting', raw)
    snap = writing_snapshot(store, 'one', JOB, resume_variant_id=material['id'])
    assert snap['resume_base']['text'] == raw
    assert store.get('one', 'document', 'resume')['text'] == RESUME


def test_full_inspected_posting_is_used_instead_of_discovery_summary(tmp_path):
    store = setup(tmp_path)
    job = {**JOB, 'description': 'Short discovery summary.', 'posting_text': JOB['description'] + '\nSpecific requirement: workflow documentation.'}
    snap = writing_snapshot(store, 'one', job)
    assert snap['job']['description'] == job['posting_text']
    assert snap['job']['description_basis'] == 'inspected_posting'
    assert snap['job']['discovery_summary'] == 'Short discovery summary.'


def test_isolated_numeric_fragment_does_not_pass_as_contextual_evidence(tmp_path):
    snap = writing_snapshot(setup(tmp_path), 'one', JOB)
    args = letter_submission(snap)
    args['cover_letter_paragraphs'][0]['citations'][0]['quote'] = '12 implementation'
    with pytest.raises(ValueError, match='contextual'):
        validate_drafts(args, snap)


def test_source_bound_excerpt_ids_expand_to_complete_original_quotes(tmp_path):
    snap = writing_snapshot(setup(tmp_path), 'one', JOB)
    source = snap['sources'][snap['resume_base']['source_id']]
    evidence = next(e for e in writing_evidence(source) if e['quote'].startswith('Led customer'))
    args = letter_submission(snap)
    args['cover_letter_paragraphs'][0]['citations'] = [{'source_id': source['source_id'], 'evidence_id': evidence['evidence_id']}]
    report = validate_drafts(args, snap)
    assert report['citations'][0]['quote'] == evidence['quote']
    assert report['citations'][0]['evidence_id'] == evidence['evidence_id']
    job_sid = next(sid for sid,s in snap['sources'].items() if s['source_kind'] == 'job_description')
    args['cover_letter_paragraphs'][0]['citations'][0]['source_id'] = job_sid
    with pytest.raises(ValueError, match='exact quote'):
        validate_drafts(args, snap)


def test_normalized_pdf_restores_role_heading_boundaries_without_word_changes():
    words = ('EXPERIENCE Alpha | Coordinator 2023–2024 ● ' + 'Coordinated useful projects across many teams. ' * 5
             + 'NYPA (New York Power Authority) | Supply Intern 2022 ● Built reporting tools for users. '
             + 'SELECTED PROJECTS Pathwise | Founder 2025 ● Built a planner for users.')
    raw = '\n \n'.join(words.split())
    result = document_source({'id': 'pdf', 'name': 'resume.pdf', 'text': raw})
    assert '\n\nNYPA (New York Power Authority) |' in result['text']
    assert result['text'].split() == raw.split()


def test_existing_cover_retargets_observed_role_without_overwriting_base(tmp_path):
    store = setup(tmp_path)
    old = 'I am applying for the Reporting Analyst position at Old Employer.'
    base = old + '\n\nI led customer onboarding for 12 implementation projects.\n\nThank you for your consideration.'
    material = save_material(store, 'one', 'cover_letter_base', 'Reusable letter', base)
    snap = writing_snapshot(store, 'one', JOB)
    job_source = next(s for s in snap['sources'].values() if s['source_kind'] == 'job_description')
    evidence = writing_evidence(job_source)[0]
    after = 'I am applying for the Implementation Coordinator position at Example Systems.'
    report = validate_drafts(no_change(cover_letter_edits=[{'before': old, 'after': after,
        'reason': 'Use the observed target role and employer.',
        'citations': [{'source_id': job_source['source_id'], 'evidence_id': evidence['evidence_id']}]}]), snap)
    assert report['cover_letter_text'].startswith(after)
    assert store.get('one', 'writing_material', material['id'])['text'] == base


def test_long_review_summary_is_bounded_without_repair_and_raw_trace_survives(tmp_path):
    store = setup(tmp_path)
    rid = enqueue_writing(store, 'one', JOB)
    run = store.claim()
    args = letter_submission(run['payload']['snapshot'])
    args['summary'] = 'Useful evidence-backed tailoring. ' * 25
    original_summary = args['summary']
    model = Model([('submit_drafts', args)])
    execute_writing(store, run, model)
    result = store.runs('one')[0]
    assert result['status'] == 'completed' and model.calls == 1
    assert result['writing_report']['summary'] == original_summary[:500]
    event = next(e for e in store.events('one', rid) if e['kind'] == 'tool_started')
    assert event['payload']['arguments']['summary'] == original_summary


def test_short_server_excerpt_is_valid_but_does_not_bypass_source_kind_or_numbers(tmp_path):
    snap = writing_snapshot(setup(tmp_path), 'one', JOB)
    source = snap['sources'][snap['resume_base']['source_id']]
    evidence = next(e for e in writing_evidence(source) if e['quote'] == 'Project Coordinator')
    args = letter_submission(snap)
    paragraph = args['cover_letter_paragraphs'][0]
    paragraph['text'] = 'My background includes project coordination.'
    paragraph['citations'] = [{'source_id': source['source_id'], 'evidence_id': evidence['evidence_id']}]
    assert validate_drafts(args, snap)['review_required']
    paragraph['text'] = 'I coordinated 50 projects.'
    with pytest.raises(ValueError, match='numbers'):
        validate_drafts(args, snap)
    paragraph['text'] = 'My background includes project coordination.'
    job_source = next(s for s in snap['sources'].values() if s['source_kind'] == 'job_description')
    job_evidence = next(e for e in writing_evidence(job_source) if e['quote'] == 'Role: ' + JOB['title'])
    paragraph['citations'] = [{'source_id': job_source['source_id'], 'evidence_id': job_evidence['evidence_id']}]
    with pytest.raises(ValueError, match='candidate evidence'):
        validate_drafts(args, snap)

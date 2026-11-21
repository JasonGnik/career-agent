import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from career_agent.api import create_app, LOCAL_SCOPE
from career_agent.claim_checker import LETTER_ANALYZE, LETTER_RECHECK, check_cover_sentence, check_line
from career_agent.cover_letter import build_cover_letter, voice_samples, voice_context, WRITE
from career_agent.profile_facts import import_document, profile_facts
from career_agent.providers import BudgetStop
from career_agent.store import Store
from career_agent.tailoring import tailor_resume
from cover_fake import cover_call, paragraph, sentence

JOB = dict(title='QA Engineer', company='Fictional Meter', description='Test lab devices using Python.')


@pytest.fixture
def candidate(tmp_path):
    store = Store(tmp_path)
    path = Path(__file__).parent / 'fixtures/profile/resume.txt'
    doc = import_document(store, 'candidate', path.read_bytes(), path.name, 'resume')
    resume = tailor_resume(store, 'candidate', JOB, resume_id=doc['id'])
    return store, resume


def test_checked_sentences_receive_map_stretch_voice_and_only_cited_evidence(candidate):
    store, resume = candidate
    samples = [dict(file=str(i), excerpt='Voice only', preferred=i < 2) for i in range(3)]
    skill = next(f['id'] for f in profile_facts(store, 'candidate') if f['key'].startswith('skills.'))
    resume['requirement_map'] = {'requirements': [dict(state='undersold', fact_ids=[skill], quote='using Python')]}
    inspected = []
    def call(step, ctx):
        if step == WRITE:
            assert ctx['fit_tier'] == 'stretch' and ctx['stretch_evidence'] == [skill]
            assert ctx['stretch_gaps'] == ['Device calibration']
            assert ctx['requirement_map'] == resume['requirement_map'] and ctx['tailored_resume']
            assert ctx['voice_samples'] == {'target': samples[:2], 'secondary': samples[2:]}
            assert 'undersold' in step.prompt and 'missing years' in step.prompt
        if step.name == 'check_atomic_claims_batch':
            inspected.extend(u['line'] for u in ctx['units'])
            assert 'voice_samples' not in ctx
            [posting] = [f for f in ctx['cited_facts'] if f['id'] == 'posting']
            assert JOB['description'] in posting['quote']
            assert all('posting' in u['eligible_ids'] for u in ctx['units'])
        return cover_call(step, ctx)
    letter = build_cover_letter(store, 'candidate', dict(JOB, fit_tier='stretch', stretch_evidence=[skill, 'bad'],
                                stretch_gaps=['Device calibration']),
                                resume, call=call, samples=samples)
    assert inspected == [s['text'] for s in letter['sentences']]
    assert all(s['claims'] and s['verdict'] == 'supported' for s in letter['sentences'])
    assert letter['sentences'][-1]['kind'] == 'motivation'
    assert letter['text'] == '\n\n'.join(letter['paragraphs'])
    assert voice_context([{'excerpt': 'First'}, {'excerpt': 'Second'}])['secondary'] == []


@pytest.mark.parametrize('repair', [False, True])
def test_one_targeted_revision_drops_and_reflows(candidate, repair):
    store, resume = candidate
    skill = next(f['id'] for f in profile_facts(store, 'candidate') if f['key'] == 'skills.sql')
    def call(step, ctx):
        if step == WRITE:
            return dict(paragraphs=[paragraph('opening', sentence('Your team works on meters.', 'posting')),
                                    paragraph('evidence', sentence('I built submarines.', 'withdrawn')),
                                    paragraph('evidence', sentence('I know SQL.', skill)),
                                    paragraph('closing', sentence('Thank you.', 'none'))])
        if step.name == 'revise_cover_sentence':
            assert 'claim basis' in ctx['rejected_sentence']['reason']
            return sentence('I work with SQL.', skill) if repair else sentence('I built submarines.', 'none')
        if ctx.get('line') == 'I built submarines.':
            # Even a faulty positive verdict cannot cite "none" for a candidate fact.
            return dict(claims=[dict(text=ctx['line'], basis='candidate', types=['plain'], fact_ids=[],
                                     reason='No evidence.', verdict='supported')])
        return cover_call(step, ctx)
    letter = build_cover_letter(store, 'candidate', JOB, resume, call=call)
    assert len(letter['attempts']) == 10 and 'submarines' not in letter['text']
    assert len(letter['paragraphs']) == (4 if repair else 3)
    assert [s['paragraph_index'] for s in letter['sentences']] == list(range(len(letter['paragraphs'])))
    assert any('evidence paragraph' in f for f in letter['flags']) != repair
    assert any('short letter' in f for f in letter['flags'])


@pytest.mark.parametrize('basis,ids,expected', [('candidate', ['posting'], 'incomplete'),
                                              ('employer', ['candidate'], 'incomplete'),
                                              ('employer', ['posting'], 'supported')])
def test_embedded_premise_in_motivation_requires_correct_source(basis, ids, expected):
    facts = {i: dict(id=i, key=i, value='Test devices', quote='Test devices') for i in ids}
    def checker(step, ctx):
        return dict(claims=[dict(text=t, basis=b, fact_ids=refs, types=['plain'],
            reason='Compared the premise.', verdict='supported')
            for t, b, refs in [('I am excited', 'motivation', []), ('Your mission is testing devices', basis, ids)]])
    result = check_line(checker, "I'm excited by your mission to test devices.", ids, facts, facts, cover_letter=True)
    assert result['verdict'] == expected


@pytest.mark.parametrize(('verdict', 'reason'), [
    ('supported', 'The inventory record lists this many kits.'),
    ('unsupported', 'The inventory record gives no count for assemblies.'),
    ('maybe', 'The counted object is unclear.'),
    ('supported', '  '),
])
def test_cover_tool_decision_needs_a_valid_enum_reason_and_citation(verdict, reason):
    fact = dict(id='inventory', key='experience.shop.bullet.audit',
                value='I audited five kits.', quote='I audited five kits.')
    line = fact['quote'] if verdict == 'supported' else 'I audited five assemblies.'
    calls = []

    def model(step, ctx):
        calls.append(step)
        decision = dict(fact_ids=['inventory'], reason=reason, verdict=verdict)
        if step == LETTER_ANALYZE:
            return dict(claims=[dict(text=line, types=['metric'], basis='candidate', **decision)])
        return dict(decisions=[dict(index=0, **decision)])

    result = check_cover_sentence(model, line, ['inventory'], {'inventory': fact}, ['inventory'])
    if verdict == 'maybe' or not reason.strip():
        assert result['verdict'] == 'incomplete' and result['retried_step'] == LETTER_ANALYZE.name
        assert calls == [LETTER_ANALYZE, LETTER_ANALYZE]
    else:
        assert result['verdict'] == verdict and result['retried_step'] is None
        assert calls == ([LETTER_ANALYZE, LETTER_RECHECK] if verdict == 'supported' else [LETTER_ANALYZE])


@pytest.mark.parametrize('key,limit', [('max_words', 20), ('max_characters', 120)])
def test_enforce_posting_limit_on_checked_text(candidate, key, limit):
    store, resume = candidate
    prompt = f'Describe an example in at most {limit} ' + ('words.' if key == 'max_words' else 'characters.')
    def call(step, ctx):
        raw = cover_call(step, ctx)
        if step.name == 'read_letter_instructions':
            raw.update(quotes=[prompt], **{key: limit})
        if step == WRITE:
            assert ctx['instructions']['quotes'] == [prompt]
        return raw
    letter = build_cover_letter(store, 'candidate', dict(JOB, letter_prompt=prompt), resume, call=call)
    assert letter['text'] and (len(letter['text'].split()) if key == 'max_words' else len(letter['text'])) <= limit
    assert any(a.get('omitted_reason') for a in letter['attempts'])


@pytest.mark.parametrize('state', ['prohibited', 'personal'])
def test_respect_personal_writing_before_writer(candidate, state):
    store, resume = candidate
    def call(step, ctx):
        assert step.name == 'read_letter_instructions'
        return dict(state=state, quotes=[ctx['letter_prompt']], max_words=None, max_characters=None)
    letter = build_cover_letter(store, 'candidate', dict(JOB, letter_prompt='Please write personally.'), resume, call=call)
    assert not letter['text'] and letter['instructions']['state'] == state


def test_budget_stops_entire_letter(candidate):
    store, resume = candidate
    def call(step, ctx):
        if step.name.startswith('check_atomic_claims'):
            raise BudgetStop('Cap reached')
        return cover_call(step, ctx)
    with pytest.raises(BudgetStop):
        build_cover_letter(store, 'candidate', JOB, resume, call=call)


@pytest.mark.parametrize('repair', [True, False])
def test_incomplete_nested_letter_array_redrafts_once_before_checking(candidate, repair):
    store, resume = candidate
    drafts = []
    def call(step, ctx):
        if step == WRITE:
            drafts.append(ctx)
            raw = cover_call(step, ctx)
            raw['paragraphs'][0]['sentences'][0]['text'] = 'Your posting calls this "lab testing".'
            if len(drafts) == 1 or not repair:
                raw['paragraphs'] = json.dumps(raw['paragraphs']).replace(r'\"', '"')
            return raw
        if step.name == 'check_atomic_claims':
            assert repair and len(drafts) == 2
        return cover_call(step, ctx)

    job = dict(JOB, description='Your posting calls this "lab testing".')
    letter = build_cover_letter(store, 'candidate', job, resume, call=call)
    assert len(drafts) == 2 and drafts[1]['previous_response_error'] == 'paragraphs (list_type)'
    assert bool(letter['sentences']) == repair
    assert any('paragraphs (list_type)' in f for f in letter['flags']) != repair


def test_empty_checked_letter_gets_one_new_draft(candidate):
    store, resume = candidate
    def call(step, ctx):
        if step == WRITE and 'retry_instruction' not in ctx:
            return dict(paragraphs=[paragraph(purpose, sentence('I built meters.', 'unknown'))
                                    for purpose in ('opening', 'evidence', 'closing')])
        if step == LETTER_ANALYZE and ctx['line'] == 'I built meters.':
            assert ctx['valid_fact_ids'] and 'unknown' not in ctx['valid_fact_ids']
            return dict(claims=[dict(text=ctx['line'], basis='candidate', types=['plain'], fact_ids=[],
                                     verdict='unsupported', reason='No meter-building evidence.')])
        if step.name == 'revise_cover_sentence':
            return sentence('I built meters.', 'unknown')
        return cover_call(step, ctx)

    letter = build_cover_letter(store, 'candidate', JOB, resume, call=call)
    assert letter['text'] and 'I built meters.' not in letter['text']
    assert [a['draft_attempt'] for a in letter['attempts']] == [1] * 6 + [2] * 4


def test_voice_upload_and_versioned_preference(tmp_path):
    app = create_app(tmp_path)
    client = TestClient(app)
    text = 'Thank you for considering my application.'
    upload = client.post('/documents?kind=cover_letter&preferred=true', files={'file': ('formal.txt', text)})
    upload.raise_for_status()
    assert voice_samples(app.state.store, LOCAL_SCOPE) == [dict(file='formal.txt', excerpt=text, preferred=True)]
    edit = dict(base_id=upload.json()['id'], kind='cover_letter', name='formal.txt', text=text, expected_version=1)
    updated = client.put('/materials', json={**edit, 'preferred': False})
    assert updated.json()['version'] == 2 and not updated.json()['preferred']
    assert not profile_facts(app.state.store, LOCAL_SCOPE)


@pytest.mark.parametrize('extras, capped', [(0, False), (2, True)])
def test_default_length_after_independent_sentence_checks(candidate, extras, capped):
    store, resume = candidate
    inspected = []
    def call(step, ctx):
        raw = cover_call(step, ctx)
        if step == WRITE:
            for p in raw['paragraphs']:
                # Exercise a writer row that contains two sentences with shared citations.
                p['sentences'].extend([sentence("I would welcome a discussion of your priorities. "
                                                "I'd like to hear more about this opportunity.", 'none')] * (4 + extras))
            skill = next(f for f in ctx['profile_facts'] if f['key'] == 'skills.sql')
            raw['paragraphs'][2]['sentences'][0] = sentence('My skills include SQL.', skill['id'])
        if step.name == 'check_atomic_claims_batch':
            inspected.extend(u['line'] for u in ctx['units'])
        return raw
    letter = build_cover_letter(store, 'candidate', JOB, resume, call=call)
    assert 250 <= len(letter['text'].split()) <= 380 and len(letter['paragraphs']) == 4
    assert not letter['flags']
    assert all("priorities. I'd" not in text for text in inspected)
    assert set(inspected) == {row['text'] for row in letter['attempts']}
    assert len(inspected) < len(letter['attempts'])
    assert any(a.get('omitted_reason') for a in letter['attempts']) == capped


def test_selected_base_and_optional_omission(candidate):
    from career_agent.writing_store import save_material
    store, resume = candidate
    base = save_material(store, 'candidate', 'cover_letter_base', 'Sample', 'I would welcome a conversation.')
    def call(step, ctx):
        if step == WRITE:
            assert ctx['selected_base'] == base['text']
        if step.name == 'check_atomic_claims':
            assert 'selected_base' not in ctx
        return cover_call(step, ctx)
    letter = build_cover_letter(store, 'candidate', JOB, resume, call=call, base_id=base['id'])
    assert letter['instructions']['base_revision_id'] == base['revision_id']
    omitted = build_cover_letter(store, 'candidate', JOB, resume, call=call, include=False)
    assert not omitted['text'] and not omitted['flags'] and omitted['instructions']['state'] == 'omitted'


@pytest.mark.parametrize('factual', [False, True])
def test_numeric_intention_and_numeric_candidate_premise(factual):
    text = "I'd welcome fifteen minutes to discuss the role."
    if factual:
        text = 'I have fifteen years of project management experience.'
    fact = dict(id='project', key='experience.a.bullet.1', value='Managed projects.', quote='Managed projects.')
    ids = ['project'] if factual else []
    def model(step, ctx):
        evidence = dict(fact_ids=ids, verdict='supported', reason='Checked the assertion.')
        if step.name == 'check_atomic_claims':
            return dict(claims=[dict(text=text, basis='candidate' if factual else 'motivation', types=['metric'], **evidence)])
        return dict(decisions=[dict(index=0, **evidence)])
    result = check_line(model, text, ids or ['none'], {'project': fact}, ['project'], cover_letter=True)
    assert result['verdict'] == ('unsupported' if factual else 'supported')


def test_posting_minimum_can_exceed_default_maximum(candidate):
    store, resume = candidate
    prompt = 'Please write at least 400 words about the role.'
    def call(step, ctx):
        raw = cover_call(step, ctx)
        if step.name == 'read_letter_instructions':
            raw.update(quotes=[prompt], min_words=400)
        if step == WRITE:
            for p in raw['paragraphs']:
                p['sentences'].extend([sentence('I would welcome the opportunity to discuss the work and hear more '
                                               'about your priorities for this role.', 'none')] * 6)
        return raw
    letter = build_cover_letter(store, 'candidate', dict(JOB, letter_prompt=prompt), resume, call=call)
    assert len(letter['text'].split()) >= 400
    assert not any('length' in flag for flag in letter['flags'])

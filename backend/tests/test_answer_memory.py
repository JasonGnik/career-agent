"""Public regressions outside the frozen benchmark."""
from contextlib import closing
import json
import sqlite3

from fastapi.testclient import TestClient
import pytest

from career_agent.api import create_app, LOCAL_SCOPE
from career_agent.answer_memory import MemorySnapshot, resolve_question
from career_agent.ats_schema import FormField
from career_agent.deck_answers import remember_answer
from career_agent.memory_store import revision
from career_agent.profile_facts import _manual_fact, _replace
from career_agent.question_families import canonical_response_key
from career_agent.store import Store, now

JOB = dict(company='Studio', url='https://example.invalid/1')
OTHER = dict(company='Other', url='https://example.invalid/2')


def control(label, kind='text', **kw):
    return FormField(id='q', name='q', label=label, type=kind, raw_type=kind, required=True, **kw)


def approve(store, question, value):
    with store.db() as db:
        remember_answer(db, LOCAL_SCOPE, question, JOB, value, finder_id=1, stamp=now())


def test_replay_preserves_history_and_rolls_back(tmp_path, monkeypatch):
    with closing(sqlite3.connect(tmp_path / 'application.db')) as db:
        db.execute('CREATE TABLE records(scope,kind,id,payload,created_at,PRIMARY KEY(scope,kind,id))')
        history = [('a', 'question_bank', 'q', '{"label":"City","count":4}', now()),
                   ('a', 'apply_answer', 'k', '{"question":"City","answer":"Seattle"}', now())]
        db.executemany('INSERT INTO records VALUES (?,?,?,?,?)', history)
        db.commit()
    for _ in range(2):
        store = Store(tmp_path)
        with store.db() as db:
            assert db.execute('SELECT count(*) FROM answer_observations').fetchone()[0] == 2
            assert list(map(tuple, db.execute('SELECT * FROM records ORDER BY rowid'))) == history
            assert revision(db, 'a') == 1
    with pytest.raises(RuntimeError):
        with store.db() as db:
            _replace(db, 'a', _manual_fact('identity.city', 'Chicago'), now())
            _replace(db, 'a', _manual_fact('identity.state', 'IL'), now())
            assert revision(db, 'a') == 2
            monkeypatch.setattr('career_agent.memory_store.activate', lambda *a: (_ for _ in ()).throw(RuntimeError()))
            _replace(db, 'a', _manual_fact('application.response.text-1', 'Demo'), now())
    with store.db() as db:
        assert revision(db, 'a') == 1
        assert db.execute('SELECT count(*) FROM profile_facts').fetchone()[0] == 0
        assert db.execute('SELECT count(*) FROM answer_observations').fetchone()[0] == 2


def test_fts_hypothesis_is_private_scoped_and_never_an_answer(tmp_path):
    store = Store(tmp_path)
    prior = control('Years of professional experience with C++')
    approve(store, prior, '3')
    approve(store, control('First name'), 'Example')
    query = control('Do you have experience with C++?', 'boolean')
    snapshot = MemorySnapshot(store, LOCAL_SCOPE)
    with store.db() as db:
        rows = db.execute('SELECT * FROM memory_fts').fetchall()
        assert len(rows) == 1 and 'Example' not in str(tuple(rows[0]))
    for snapshot.fts in (True, False):
        hit = resolve_question(snapshot, query, OTHER)
        assert hit.state == 'confirm' and hit.value == 'Yes' and hit.needs_review and hit.observation_ids
        for other in ['C#', 'C', '.NET']:
            miss = resolve_question(snapshot, control(f'Do you have experience with {other}?','boolean'), OTHER)
            assert miss.state == 'ask' and not miss.retrieved_ids
    isolated = resolve_question(MemorySnapshot(store, 'other'), query, OTHER)
    assert isolated.state == 'ask' and not isolated.retrieved_ids
    approve(store, prior, '0')
    assert resolve_question(snapshot, query, OTHER).state == 'ask'
    assert resolve_question(MemorySnapshot(store, LOCAL_SCOPE), query, OTHER).state == 'ask'


def test_no_provider_on_reads(tmp_path, monkeypatch):
    attempts = []

    def forbidden(*args, **kwargs):
        attempts.append('provider')
        raise AssertionError('Unexpected provider call')

    for module in ('providers.AnthropicProvider', 'openai_provider.OpenAIProvider',
                   'codex_provider.ClaudeProvider', 'codex_provider.CodexProvider'):
        monkeypatch.setattr('career_agent.' + module, forbidden)
    (tmp_path / 'apply-profile.json').write_text(json.dumps({'location':{'city':'Chicago'}}))
    with TestClient(create_app(tmp_path)) as client:
        for endpoint in ('profile', 'profile/onboarding', 'profile/onboarding/optional', 'profile/interview/next',
                         'apply-deck', 'apply-deck/intake', 'apply-deck/missing-facts'):
            assert client.get('/' + endpoint).status_code == 200
        snapshot = MemorySnapshot(client.app.state.store, LOCAL_SCOPE)
        city = resolve_question(snapshot, control('Current city'), JOB)
        assert city.state == 'resolved' and city.value == 'Chicago'
        assert resolve_question(snapshot, control('Current city', section='Reference'), JOB).value is None
    assert attempts == []


def test_canonical_groups():
    def key(label, job=JOB):
        return canonical_response_key(control(label), job)
    assert key('Describe a process you improved') == key('Tell us about a time you streamlined a process', OTHER)
    assert key('Describe a process you improved')
    assert key('Why this company?') != key('Why this company?', OTHER)
    assert key('Describe your work in C++') != key('Describe your work in C#')
    assert key('Please provide additional detail if appropriate.') != key('Please provide additional detail if appropriate.', OTHER)


@pytest.mark.parametrize('country', ['Austria','France','Portugal','Japan'])
def test_explicit_authorization_uses_the_posting_country_registry(tmp_path, country):
    store = Store(tmp_path)
    prior = control(f'Are you authorized to work lawfully in {country}?', 'boolean')
    approve(store, prior, 'Yes')
    snapshot = MemorySnapshot(store, LOCAL_SCOPE)
    question = control(f'Are you legally authorized to work in {country}?', 'boolean')
    assert resolve_question(snapshot, question, OTHER, country=country).value == 'Yes'
    assert resolve_question(snapshot, question, OTHER, country='Canada').value is None
    for ambiguous in ('CA', 'Berlin', 'United States and Canada', 'Japan without restriction'):
        target = control(f'Are you legally authorized to work in {ambiguous}?', 'boolean')
        assert resolve_question(snapshot, target, OTHER).value is None


def test_compatible_text_controls_and_enrollment():
    pronunciation = control('Name pronunciation', section='Personal Information',
        description='Please share the phonetic spelling of your name to help our team pronounce it correctly.')
    other = control('Please list your name pronunciation so our team can address you correctly.',
                    'textarea', section='Name pronunciation')
    assert canonical_response_key(pronunciation, JOB) == canonical_response_key(other, OTHER)
    desc = "Like a bachelor's, master's, or PhD program"
    a = control('Are you currently enrolled in full-time education?', 'boolean', section='Application', description=desc)
    b = control('Are you currently enrolled in full time education program?', 'boolean', section='Application', description=desc)
    assert canonical_response_key(a, JOB) == canonical_response_key(b, OTHER)
    assert canonical_response_key(a, JOB) != canonical_response_key(b.model_copy(update={'description':'Study abroad'}), OTHER)


def test_only_explicit_unflagged_travel_ceiling_resolves_interview(tmp_path):
    from career_agent.deck_answers import load_profile, matching_rule
    from career_agent.onboarding import interview_facts, optional_questions
    from career_agent.profile_facts import edit_fact

    path = tmp_path / 'apply-profile.json'
    def write(value, flag=False):
        path.write_text(json.dumps({'standard_answers': [dict(match=['travel'], answer=value, flag=flag)]}))

    write('Yes')
    store = Store(tmp_path)
    for answer, flag in [('Yes', False), ('Up to 30%', True), ('20-30%', False)]:
        write(answer, flag)
        assert any(q['id'] == 'criteria.travel_limit' for q in optional_questions(interview_facts(store, LOCAL_SCOPE)))
    write('Up to 30%')
    facts = interview_facts(store, LOCAL_SCOPE)
    limit, = [r for r in facts if r['key'] == 'criteria.travel_limit']
    assert limit['value'] == 30 and limit['quote'] == 'Up to 30%'
    assert not any(q['id'] == 'criteria.travel_limit' for q in optional_questions(facts))
    edit_fact(store, LOCAL_SCOPE, limit['id'], '15%')
    _, _, cfg = load_profile(Store(tmp_path), LOCAL_SCOPE)
    assert matching_rule('what percent of travel are you available for', cfg.standard_answers).answer == 'Up to 15%'


def test_distinct_language_approvals_survive_the_same_store(tmp_path):
    store = Store(tmp_path)
    for skill, value in [('C++', 'Yes'), ('C#', 'No'), ('C', 'Yes')]:
        approve(store, control(f'Have you used {skill}?', 'boolean'), value)
    snapshot = MemorySnapshot(store, LOCAL_SCOPE)
    for skill, value in [('C++', 'Yes'), ('C#', 'No'), ('C', 'Yes')]:
        assert resolve_question(snapshot, control(f'Do you have experience with {skill}?', 'boolean'), OTHER).value == value


@pytest.mark.parametrize('label', ['Have you worked here?', 'Do you hold a security clearance?',
                                   'Do you require sponsorship?', 'Do you speak fluent English?'])
def test_unknown_answer_is_not_a_negative_proposal(label):
    from career_agent.deck_choices import choice_proposal
    proposal = choice_proposal(control(label, 'boolean'), {}, {})
    assert proposal.value is None and proposal.needs_review


def test_clearance_responses_require_same_jurisdiction(tmp_path):
    from career_agent.deck_answers import response_key
    store = Store(tmp_path)
    question = control('Do you currently hold a security clearance?', 'boolean')
    key = canonical_response_key(question, JOB, country='Canada')
    assert key and key != canonical_response_key(question, OTHER, country='United States')
    assert canonical_response_key(question, JOB) != canonical_response_key(question, OTHER)
    with store.db() as db:
        for source in (key, response_key(question, JOB)):
            _replace(db, LOCAL_SCOPE, _manual_fact(source, 'Yes'), now())
    snapshot = MemorySnapshot(store, LOCAL_SCOPE)
    assert resolve_question(snapshot, question, OTHER, country='Canada').value == 'Yes'
    assert resolve_question(snapshot, question, OTHER, country='United States').state == 'ask'


def test_unrestricted_answer_never_establishes_other_legal_assertions(tmp_path):
    question = control('Are you authorized to work without restriction in the United States?', 'boolean')
    store = Store(tmp_path)
    key = canonical_response_key(question, JOB, country='United States')
    assert key
    with store.db() as db:
        _replace(db, LOCAL_SCOPE, _manual_fact(key, 'Yes'), now())
    snapshot = MemorySnapshot(store, LOCAL_SCOPE)
    assert resolve_question(snapshot, question, OTHER, country='United States').value == 'Yes'
    for country in ('', 'Canada'):
        assert not resolve_question(snapshot, question, JOB, country=country).value
    for label in ('Are you a US citizen?', 'Are you legally authorized to work in the United States?',
                  'Will you need sponsorship to work in the US?', 'Do you hold an active security clearance?'):
        assert not resolve_question(snapshot, control(label, 'boolean'), OTHER, country='United States').value
    for field in (question.model_copy(update={'section': 'Please answer for your spouse'}),
                  question.model_copy(update={'description': 'For the next five years'}),
                  question.model_copy(update={'survey': True})):
        assert not resolve_question(snapshot, field, OTHER, country='United States').value


def test_contextual_clearance_answer_survives_refresh_only_in_original_scope(tmp_path):
    store = Store(tmp_path)
    question = control('This role requires active clearance. Do you meet this condition?', 'boolean')
    key = canonical_response_key(question, JOB, country='United States')
    assert key
    with store.db() as db:
        _replace(db, LOCAL_SCOPE, _manual_fact(key, 'No'), now())
    snapshot = MemorySnapshot(store, LOCAL_SCOPE)
    assert resolve_question(snapshot, question, JOB, country='United States').value == 'No'
    assert not resolve_question(snapshot, question, JOB, country='Canada').value
    assert not resolve_question(snapshot, question, OTHER, country='United States').value


@pytest.mark.parametrize('prior,target,other', [
    ('In which city are you currently living?', 'Home city', 'Preferred city'),
    ('Provide your present employer', 'Company name (current)', 'Former employer'),
    ('Enter the name of your current company', 'Who is your present employer?', 'Most recent employer'),
    ('Your present job title', 'Current role', 'Title you want'),
    ('Have you ever used .NET?', 'Have you worked with .NET before?', 'Have you managed a .NET team?'),
    ('How many years have you worked with C# professionally?',
     'Years of professional experience with C#', 'Years of professional experience with C++'),
    ('Are you willing to travel up to one quarter of the time?', 'Are you willing to travel at most 25%?',
     'Are you willing to travel at least 25%?'),
    ('Do you currently possess a security clearance?', 'Is your security clearance active?',
     'Are you eligible for a security clearance?'),
    ('Do you have the legal right to work in Canada?', 'Can you legally work in Canada?',
     'Can you legally work in Canada without restriction?'),
    ('Will you require sponsorship in Canada in the future?', 'Will you need sponsorship in the future to work in Canada?',
     'Do you currently need sponsorship to work in Canada?'),
])
def test_general_language_variants_respect_modifiers(prior, target, other):
    from career_agent.question_families import classify
    def meaning(label):
        return classify(control(label), JOB, country='Canada')
    left, right, boundary = map(meaning, (prior, target, other))
    assert left.reusable and left.question_key == right.question_key
    assert left.question_key != boundary.question_key


def test_explicit_finder_workplace_label_survives_round_trip(tmp_path):
    from career_agent.finder.options import Selections
    from career_agent.finder.queue import persist_settings
    from career_agent.onboarding import interview_facts, questions

    store = Store(tmp_path)
    with store.db() as db:
        persist_settings(db, LOCAL_SCOPE, Selections(workplace=['On-site']))
    rows = questions(interview_facts(store, LOCAL_SCOPE))
    assert next(q['answer'] for q in rows if q['id'] == 'workplace_types') == 'On-site'


@pytest.mark.parametrize('a,b', [
    ('Work authorization in Canada', 'Work authorization in France'),
    ('What country are you from?', 'Country of residence'),
    ('What country would you like to live in?', 'Country of residence'),
    ('Which city would you choose?', 'Home city'),
    ('Would you work for an employer in Canada?', 'Who currently employs you?'),
    ('Will you require sponsorship in Canada in the future?', 'Do you need sponsorship in Canada now?'),
    ('What city are you moving to?', 'Home city'),
    ('Have you worked with Python?', 'Have you managed a team working in Python?'),
    ('How many years have you used Go?', 'How many years have you used Go professionally?'),
    ('How many years of paid work with C++?', 'How many years of paid work with C#?'),
    ('Were you ever employed by Studio?', 'Have you ever worked with Studio?'),
    ('Are you willing to travel up to 25%?', 'Are you willing to travel 25-30%?'),
])
def test_qualifiers_survive_concept_extraction(a, b):
    from career_agent.question_families import classify
    assert classify(control(a), JOB, country='Canada').question_key != classify(
        control(b), JOB, country='Canada').question_key

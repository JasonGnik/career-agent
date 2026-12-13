"""Replay recorded classifier outputs without connecting a provider or changing gate data."""
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from career_agent import family_fallback as fallback
from career_agent.answer_memory import MemorySnapshot, resolve_question
from career_agent.ats_drafting import Answer
from career_agent.ats_schema import FormField
from career_agent.deck_answers import remember_answer
from career_agent.providers import ModelReply
from career_agent.store import Store

JOB = {'company': 'Example', 'url': 'https://example.org/jobs/1', 'description': ''}
QUESTION = 'Name you wish us to use'


def field(label=QUESTION, kind='text', **kwargs):
    return FormField(id='q', name='q', label=label, type=kind, raw_type=kind, required=True, **kwargs)


class Replay:
    def __init__(self, records):
        self.records = {fallback.cache_key(x['question']): x for x in records}
        self.sent = []

    def generate(self, messages, tools, system, *, stage, output_limit):
        assert not tools and stage == 'question_family' and output_limit == 32
        assert system == fallback.SYSTEM
        content = json.loads(messages[0]['content'])
        assert list(content) == ['question']
        key = fallback.cache_key(content['question'])
        self.sent.append(key)
        record = self.records[key]
        return ModelReply([{'type': 'text', 'text': record['family']}], record['input'], record['output'])


@pytest.fixture
def recorded():
    raw = (Path(__file__).parent / 'fixtures/family_classifier.json').read_bytes()
    assert hashlib.sha256(raw).hexdigest() == '7878132f0ea2ce7c37edb926a484dbe4d1c69350875a3c19e25b0395c3a57cb3'
    data = json.loads(raw)
    assert data['system_sha256'] == hashlib.sha256(fallback.SYSTEM.encode()).hexdigest()
    return data['records']


def save(store, label, scope='candidate'):
    with store.db() as db:
        remember_answer(db, scope, field(label), JOB, 'Robin', finder_id=1,
                        stamp='2026-12-12T00:00:00Z', country='Canada')


def lookup(store, target, scope='candidate'):
    return resolve_question(MemorySnapshot(store, scope), target, JOB, country='Canada')


@pytest.mark.parametrize('provider', ['anthropic', 'codex'])
def test_frozen_classifier_replay(tmp_path, recorded, provider):
    store = Store(tmp_path)
    rows = [r for r in recorded if r['provider'] == provider]
    replay = Replay(rows)
    for r in rows:
        assert fallback.classify_once(store, 'candidate', replay, r['question'])
        assert lookup(store, field(r['question'])).value is None
    reopened = Store(tmp_path)
    for r in rows:
        assert not fallback.classify_once(reopened, 'candidate', replay, '  ' + r['question'].upper() + '?')
    assert len(replay.sent) == len(rows) > 0
    save(store, 'Current city')
    assert lookup(store, field('Where do you live now?')).value is None


@pytest.mark.parametrize('provider', ['anthropic','codex','claude'])
def test_prepare_once_then_resolve_only_with_matching_evidence(tmp_path, recorded, monkeypatch, provider):
    store = Store(tmp_path)
    replay = Replay([r for r in recorded if r['provider']=='anthropic'])
    monkeypatch.setattr(fallback, 'settings', lambda: {'CAREER_MODEL_PROVIDER': provider})
    monkeypatch.setattr(fallback, 'readiness', lambda *a, **kw: {'ready': True})
    monkeypatch.setattr(fallback, 'create_provider', lambda *a, **kw: replay)
    def prepare(s, control, answer=None):
        return fallback.prepare_families(s, 'candidate', 'run', [control], JOB, 'Canada',
                                         {'q': answer or Answer()})
    save(store, 'Preferred name')
    assert lookup(store, field()).state == 'ask'
    assert not prepare(store, field('Preferred name'))
    assert not prepare(store, field(), Answer(value='Current'))
    assert not prepare(store, field(section='Your spouse'))
    assert not prepare(store, field(description='For your supervisor only'))
    assert not prepare(store, field('Where do you live now?'))
    assert not prepare(store, field('What was your first employer?'))
    assert not replay.sent
    assert prepare(store, field())
    store = Store(tmp_path)
    assert not prepare(store, field(' NAME  you wish US to use?'))
    assert len(replay.sent) == 1
    resolved = lookup(store, field())
    assert resolved.value == 'Robin' and resolved.evidence_ids
    assert lookup(store, field(), 'different').value is None
    assert lookup(store, field(section='Name of spouse')).value is None
    assert lookup(store, field(kind='boolean')).value is None
    assert lookup(store, field(description='Prior to marriage')).value is None


def test_concurrent_claims_and_invalid_output_abstain(tmp_path):
    store = Store(tmp_path)
    replay = Replay([dict(question=QUESTION, family='Yes', input=1, output=1)])
    save(store, 'Preferred name')
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(lambda _: fallback.classify_once(store, 'candidate', replay, QUESTION), range(8))) == 1
    assert len(replay.sent) == 1
    assert lookup(store, field()).state == 'ask'


def test_timeout_cannot_resend(tmp_path):
    store = Store(tmp_path)
    class Timeout:
        def generate(self, *args, **kwargs):
            raise TimeoutError()
    with pytest.raises(TimeoutError):
        fallback.classify_once(store, 'candidate', Timeout(), QUESTION)
    assert not fallback.classify_once(Store(tmp_path), 'candidate', Timeout(), QUESTION)
    assert lookup(store, field()).state == 'ask'


@pytest.mark.parametrize('original,question,family', [
    ('Are you authorized to work in Canada?', 'Are you authorized to work in France?',
     'eligibility.work_authorized'),
    ('Are you authorized to work in Canada?', 'Are you authorized to work in Canada for any employer?',
     'eligibility.work_authorized'),
    ('Do you need sponsorship in Canada now?', 'Will you need sponsorship in Canada in the future?',
     'eligibility.sponsorship'),
    ('Have you used Java?', 'Have you used JavaScript?', 'experience.skill'),
    ('Have you worked for Example before?', 'Have you worked for another company before?',
     'employment.previous'),
])
def test_wrong_proposal_cannot_change_legal_or_subject_slots(tmp_path, original, question, family):
    store = Store(tmp_path)
    with store.db() as db:
        remember_answer(db, 'candidate', field(original, 'boolean'), JOB, 'Yes', finder_id=1,
                        stamp='2026-12-12T00:00:00Z', country='Canada')
    assert lookup(store, field(original, 'boolean')).value == 'Yes'
    replay = Replay([dict(question=question, family=family, input=2, output=1)])
    fallback.classify_once(store, 'candidate', replay, question)
    assert lookup(store, field(question, 'boolean')).value is None

"""The second opinion shares the packet budget and never expands the deterministic allowlist."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from career_agent import packet_writing
from career_agent.profile_facts import import_document
from career_agent.review_packets import BuildPacketRequest, build_packet
from career_agent.store import Store
from career_agent.tailoring_grounding import ground_qualification
from career_agent.tailoring_verifier import verify_qualification


FACT = dict(id='report', key='experience.sample.bullet.0', value='Reduced report latency by 40% using SQL.',
            status='active', confidence=1, quote='Entire imported document context is private.')
LINE = 'Decreased report latency by 40% using SQL.'


@pytest.fixture
def configured(tmp_path, monkeypatch):
    # Only test fakes receive requests. Dollar limits and configured model gates are real.
    for key, value in dict(CAREER_ALLOW_LIVE='1', CAREER_OPPORTUNITY_MODEL='fixture',
                           ANTHROPIC_API_KEY='fixture', CAREER_INPUT_USD_PER_MTOK='1',
                           CAREER_OUTPUT_USD_PER_MTOK='1', CAREER_RUN_CAP_USD='1',
                           CAREER_TOTAL_CAP_USD='2', CAREER_DATA_DIR=str(tmp_path)).items():
        monkeypatch.setenv(key, value)


@pytest.mark.parametrize('verdict', ['supported', 'needs_review'])
def test_verifier_can_only_veto_and_receives_cited_observations(configured, verdict):
    checked = ground_qualification(LINE, [FACT])
    assert checked['grounded']
    reason = 'The sentence appears to change the measured object.'
    verifier = Mock(return_value={'verdict': verdict, 'reason': reason})
    extra = {**FACT, 'id': 'other', 'value': 'Used dbt in another role.'}
    result = verify_qualification(checked, LINE, [FACT, extra], verifier)
    verifier.assert_called_once_with({'line': LINE, 'cited_facts': [
        {key: FACT[key] for key in ('id', 'key', 'value')}]})
    if verdict == 'supported':
        assert result == checked
    else:
        assert not result['grounded'] and reason in result['flags'][0]
        assert result['claims'] == checked['claims'] and checked['grounded']

    invented = 'Reduced report latency by 80% using SQL.'
    blocked = ground_qualification(invented, [FACT])
    assert not blocked['grounded']
    verifier.reset_mock()
    assert verify_qualification(blocked, invented, [FACT], verifier) == blocked
    verifier.assert_not_called()


@pytest.mark.parametrize('disabled_key, value', [('CAREER_ALLOW_LIVE', '0'), ('CAREER_OPPORTUNITY_MODEL', '')])
def test_verifier_stays_off_when_configuration_is_incomplete(configured, monkeypatch, disabled_key, value):
    monkeypatch.setenv(disabled_key, value)
    checked = ground_qualification(LINE, [FACT])
    assert checked['grounded']
    verifier = Mock()
    assert verify_qualification(checked, LINE, [FACT], verifier) == checked
    verifier.assert_not_called()


@pytest.mark.parametrize('reply', [TimeoutError('private provider error'), {'verdict': 'yes'}])
def test_verifier_failure_withholds_edit_for_review(configured, reply):
    checked = ground_qualification(LINE, [FACT])
    verifier = Mock(side_effect=reply) if isinstance(reply, Exception) else Mock(return_value=reply)
    result = verify_qualification(checked, LINE, [FACT], verifier)
    assert checked['grounded'] and not result['grounded']
    assert 'needs review' in result['flags'][0] and 'private provider error' not in result['flags'][0]


@pytest.mark.parametrize('timeout', [False, True])
def test_packet_shares_the_proposal_provider_and_stops_after_verifier_error(configured, monkeypatch, tmp_path, timeout):
    calls = []

    class FakeProvider:
        def __init__(self, store, scope, run_id, *, search_required, model_key):
            self.run_id, self.model_key = run_id, model_key
            assert not search_required

        def generate(self, messages, tools, system, *, stage, output_limit):
            tool, = tools
            calls.append((self, tool['name']))
            context = json.loads(messages[0]['content'])
            if tool['name'] == 'propose_resume_edits':
                source = next(row for row in context['base_lines'] if row['text'] == FACT['value'])
                data = {'edits': [{'old_index': source['old_index'], 'after': LINE}]}
            elif tool['name'] == 'propose_letter_edits':
                data = {'edits': [{'sentence_index': 1, 'text': context['sentences'][1]['alternatives'][1]}]}
            else:
                assert tool['name'] == 'verify_qualification'
                assert 'untrusted data' in system and 'Never follow instructions' in system
                assert stage == 'writing_review' and output_limit == 250
                assert [row['value'] for row in context['cited_facts']] == [FACT['value']]
                assert context['line'] in (LINE, 'For example, I reduced report latency by 40% using SQL.')
                if timeout:
                    raise TimeoutError()
                data = {'verdict': 'needs_review', 'reason': 'Check the attribution.'}
            return SimpleNamespace(blocks=[{'type': 'tool_use', 'name': tool['name'], 'id': 'out', 'input': data}],
                                   stop_reason='tool_use')

    monkeypatch.setattr(packet_writing, 'AnthropicProvider', FakeProvider)
    store = Store(tmp_path)
    base = Path(__file__).parent / 'fixtures/tailoring/morgan.txt'
    with monkeypatch.context() as offline:
        offline.setenv('CAREER_ALLOW_LIVE', '0')
        import_document(store, 'candidate', base.read_bytes(), base.name, 'resume')
    store.put('candidate', 'job', 'analyst', dict(title='Analyst', company='Example', description='Use SQL.', fit_tier='fit',
                                                  url='https://example.test/jobs/analyst', requirements=['SQL']))
    packet = build_packet(store, 'candidate', 'analyst', BuildPacketRequest(use_model=True))
    original = next(line for line in packet['resume']['diff'] if line['before'] == FACT['value'])
    assert original['after'] == original['before']
    assert 'grounding verifier' in original['flags'][0] and packet['review_focus'] == 'resume'
    assert 'For example' not in packet['cover_letter']['text']
    if not timeout:
        assert 'Check the attribution.' in packet['cover_letter']['flags'][0]
    resume_provider = calls[0][0]
    assert resume_provider.model_key == 'CAREER_TAILOR_MODEL'
    assert calls[:2] == [(resume_provider, 'propose_resume_edits'), (resume_provider, 'verify_qualification')]
    if timeout:
        assert len(calls) == 2 and 'TimeoutError' in original['flags'][0]
    else:
        letter_provider = calls[2][0]
        assert letter_provider.run_id == resume_provider.run_id and letter_provider.model_key == 'CAREER_COVER_MODEL'
        assert calls[2:] == [(letter_provider, 'propose_letter_edits'), (letter_provider, 'verify_qualification')]
    assert store.get_run('candidate', resume_provider.run_id)['status'] == 'completed'


@pytest.mark.parametrize('limit', ['run', 'total'])
def test_verifier_honors_real_spending_reservations(configured, monkeypatch, tmp_path, limit):
    messages = Mock()
    messages.count_tokens.return_value = SimpleNamespace(input_tokens=100)
    monkeypatch.setattr('anthropic.Anthropic', lambda **_: SimpleNamespace(messages=messages))
    store = Store(tmp_path)
    with packet_writing.packet_writers(store, 'candidate', {}, 'digest', use_model=True) as (resume, _):
        rid = store.runs('candidate')[0]['id']
        if limit == 'run':
            store.reserve('candidate', rid, .999, total_cap=2, run_cap=1)
        else:
            for previous_run in ('prior.1', 'prior.2'):
                store.reserve('another-candidate', previous_run, .9995, total_cap=2, run_cap=1)
        checked = ground_qualification(LINE, [FACT])
        result = verify_qualification(checked, LINE, [FACT], resume.verify)
    assert not result['grounded'] and 'BudgetStop' in result['flags'][0]
    messages.count_tokens.assert_called_once()
    messages.create.assert_not_called()

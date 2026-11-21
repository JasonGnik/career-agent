"""The second opinion shares the packet budget and never expands the deterministic allowlist."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from career_agent import packet_writing
from career_agent.store import Store
from career_agent.cover_grounding.grounding import ground_qualification
from career_agent.cover_grounding.verifier import verify_qualification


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


@pytest.mark.parametrize('verifier_model', [None, 'claude-haiku-5-5'])
def test_cover_verifier_model_and_timeout_share_packet_run(configured, monkeypatch, tmp_path, verifier_model):
    store = Store(tmp_path)
    monkeypatch.setenv('CAREER_COVER_MODEL', 'claude-sonnet-4-6')
    monkeypatch.setattr('anthropic.Anthropic', Mock())
    result = Mock(side_effect=[{'edits': []}, TimeoutError()])
    monkeypatch.setattr(packet_writing, 'structured_result', result)
    with packet_writing.packet_writers(store, 'candidate', {}, 'digest', use_model=True,
                                       run_id='packet', verifier_model=verifier_model) as (resume_call, letter):
        assert callable(resume_call)
        assert letter.propose({}) == {'edits': []}
        checked = ground_qualification(LINE, [FACT])
        verdict = verify_qualification(checked, LINE, [FACT], letter.verify)
        assert not verdict['grounded'] and 'TimeoutError' in verdict['flags'][0]
        assert letter.propose({}) == {'edits': []}
        with pytest.raises(RuntimeError):
            letter.verify({})
    proposal, check = (call.args for call in result.call_args_list)
    assert proposal[3].run_id == check[3].run_id == 'packet'
    assert proposal[3].model == 'claude-sonnet-4-6'
    assert check[3].model == (verifier_model or proposal[3].model)
    assert check[4]['name'] == 'verify_qualification' and check[5]['cited_facts'][0]['id'] == FACT['id']
    assert store.get_run('candidate', 'packet')['status'] == 'completed'


@pytest.mark.parametrize('limit', ['run', 'total'])
def test_verifier_honors_real_spending_reservations(configured, monkeypatch, tmp_path, limit):
    messages = Mock()
    messages.count_tokens.return_value = SimpleNamespace(input_tokens=100)
    monkeypatch.setattr('anthropic.Anthropic', lambda **_: SimpleNamespace(messages=messages))
    store = Store(tmp_path)
    with packet_writing.packet_writers(store, 'candidate', {}, 'digest', use_model=True) as (_, letter):
        rid = store.runs('candidate')[0]['id']
        if limit == 'run':
            store.reserve('candidate', rid, .999, total_cap=2, run_cap=1)
        else:
            for previous_run in ('prior.1', 'prior.2'):
                store.reserve('another-candidate', previous_run, .9995, total_cap=2, run_cap=1)
        checked = ground_qualification(LINE, [FACT])
        result = verify_qualification(checked, LINE, [FACT], letter.verify)
    assert not result['grounded'] and 'BudgetStop' in result['flags'][0]
    messages.count_tokens.assert_called_once()
    messages.create.assert_not_called()

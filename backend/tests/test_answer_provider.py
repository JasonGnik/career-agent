import json

import httpx
import pytest

from career_agent.answer_provider import Answer, InvalidAnswers, cost_usd, request_answers

FACTS = [dict(id='a', key='identity.city', value='Montréal', source='interview')]
QUESTIONS = [dict(id='1', label='City', description='', options=['Montréal', 'Toronto']),
             dict(id='2', label='Age', description='', options=[])]
ANSWERS = [Answer(field_id='1', answer='Montréal', fact_ids=['a'], derived=False),
           Answer(field_id='2', answer='', fact_ids=[], derived=False)]
TEXT = json.dumps(dict(answers=[a.model_dump() for a in ANSWERS]))


def fake_api(monkeypatch, **data):
    calls = []

    def post(url, *, headers, json, timeout):
        calls.append((url, headers, json))
        return httpx.Response(200, request=httpx.Request('POST', url), json=data)

    monkeypatch.setattr(httpx, 'post', post)
    return calls


def test_haiku_caches_facts_before_form_and_accounts_for_reads_and_writes(monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test')
    usage = dict(input_tokens=100, cache_creation_input_tokens=500, cache_read_input_tokens=400, output_tokens=90)
    calls = fake_api(monkeypatch, stop_reason='end_turn', content=[dict(type='text', text=TEXT)], usage=usage)
    assert request_answers('anthropic', None, FACTS, QUESTIONS, '2026-01-01') == (ANSWERS, usage)
    [(url, headers, body)] = calls
    assert url == 'https://api.anthropic.com/v1/messages'
    assert headers['x-api-key'] == 'test'
    assert body['model'] == 'claude-haiku-5-5'
    assert body['output_config']['format']['type'] == 'json_schema'
    [sheet, form] = body['messages'][0]['content']
    assert json.loads(sheet['text']) == dict(facts=FACTS)
    assert sheet['cache_control'] == dict(type='ephemeral')
    assert json.loads(form['text']) == dict(today='2026-01-01', questions=QUESTIONS)
    assert cost_usd('anthropic', usage) == pytest.approx(121.5e-6)


@pytest.mark.parametrize('effort', ['low', 'medium'])
def test_ember_structured_response_counts_reasoning_once(monkeypatch, effort):
    monkeypatch.setenv('META_MODEL_API_KEY', 'test')
    usage = dict(input_tokens=500, input_tokens_details=dict(cached_tokens=400),
                 output_tokens=100, output_tokens_details=dict(reasoning_tokens=75))
    output = [dict(type='reasoning'), dict(type='message', content=[dict(type='output_text', text=TEXT)])]
    calls = fake_api(monkeypatch, status='completed', output=output, usage=usage)
    assert request_answers('meta', effort, FACTS, QUESTIONS, '2026-01-01', 2048) == (ANSWERS, usage)
    [(url, headers, body)] = calls
    assert url == 'https://api.meta.ai/v1/responses'
    assert headers['Authorization'] == 'Bearer test'
    assert body['model'] == 'muse-ember-1.1'
    assert body['reasoning'] == dict(effort=effort)
    assert body['max_output_tokens'] == 2048
    assert body['text']['format']['strict'] is True
    assert body['store'] is False
    assert list(map(json.loads, body['input'].splitlines())) == [dict(facts=FACTS),
                                                              dict(today='2026-01-01', questions=QUESTIONS)]
    assert cost_usd('meta', usage) == pytest.approx(42.8e-6)


@pytest.mark.parametrize('reason,text', [('max_tokens', TEXT), ('end_turn', TEXT + ' extra'),
                                         ('end_turn', TEXT.replace('false', '"false"'))])
def test_invalid_or_truncated_output_keeps_billable_usage(monkeypatch, reason, text):
    usage = dict(input_tokens=100, output_tokens=90)
    calls = fake_api(monkeypatch, stop_reason=reason, content=[dict(type='text', text=text)], usage=usage)
    with pytest.raises(InvalidAnswers) as exc:
        request_answers('anthropic', None, FACTS, QUESTIONS, '2026-01-01', api_key='test')
    assert exc.value.usage == usage
    assert len(calls) == 1


@pytest.mark.parametrize('cached', [False, -1, 101])
def test_rejects_invalid_cache_accounting(cached):
    with pytest.raises(ValueError):
        cost_usd('meta', dict(input_tokens=100, output_tokens=2, input_tokens_details=dict(cached_tokens=cached)))

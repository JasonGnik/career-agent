from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from career_agent.api import create_app

ROUTE = '/profile/voice/usage'


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('CAREER_CONFIG_ENV_ONLY', '1')
    with TestClient(create_app(tmp_path)) as client:
        yield client


def start(client, provider='gemini'):
    call = dict(call_id=str(uuid4()), provider=provider)
    client.post(ROUTE, json=dict(**call, sequence=0)).raise_for_status()
    return call


def test_gemini_context_each_turn_retries_reloads_and_separate_calls(client, tmp_path):
    call = start(client)
    usage = dict(promptTokenCount=1000, responseTokenCount=100, thoughtsTokenCount=10, toolUsePromptTokenCount=20,
                 promptTokensDetails=[dict(modality='TEXT', tokenCount=900), dict(modality='AUDIO', tokenCount=100)],
                 responseTokensDetails=[dict(modality='AUDIO', tokenCount=100)], debug='untrusted')
    for sequence in [1, 2, 2, 1]:
        client.post(ROUTE, json=dict(**call, sequence=sequence, usage=usage)).raise_for_status()
    start(client)
    with TestClient(create_app(tmp_path)) as reopened:
        response = reopened.get(ROUTE)
    assert 'untrusted' not in response.text
    empty, saved = response.json()
    assert empty['cost_usd'] is None
    assert saved['model'] == 'gemini-4-live' and saved['id'] == call['call_id']
    assert saved['input_tokens'] == 2040 and saved['output_tokens'] == 220
    assert saved['cost_usd'] == 0.00447 and not saved['partial']


def test_realtime_cached_audio_text_and_transcription(client):
    call = start(client, 'openai')
    usage = dict(input_tokens=150, output_tokens=50,
                 input_token_details=dict(text_tokens=100, audio_tokens=50, cached_tokens=30,
                                          cached_tokens_details=dict(text_tokens=20, audio_tokens=10)),
                 output_token_details=dict(text_tokens=10, audio_tokens=40))
    client.post(ROUTE, json=dict(**call, sequence=1, usage=usage)).raise_for_status()
    transcription = dict(input_tokens=12, output_tokens=5, input_token_details=dict(audio_tokens=10, text_tokens=2))
    client.post(ROUTE, json=dict(**call, sequence=2, usage=transcription, transcription=True)).raise_for_status()
    saved, = client.get(ROUTE).json()
    assert saved['input_tokens'] == 162 and saved['output_tokens'] == 55
    assert saved['cost_usd'] == 0.0013337


def test_no_price_without_modality_details_and_flag_missing_reports(client):
    call = start(client)
    for invalid in [-1, 1.5, 'bad']:
        assert client.post(ROUTE, json=dict(**call, sequence=1, usage=dict(promptTokenCount=invalid))).status_code == 422
    client.post(ROUTE, json=dict(**call, sequence=2, usage=dict(promptTokenCount=45))).raise_for_status()
    saved, = client.get(ROUTE).json()
    assert saved['input_tokens'] == 45 and saved['cost_usd'] is None and saved['partial']

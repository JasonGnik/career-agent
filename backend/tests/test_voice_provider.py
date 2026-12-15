import asyncio

import httpx
import pytest

from career_agent.voice_call import TOOL
from career_agent.voice_provider import create_session


@pytest.mark.parametrize('provider', ['openai', 'gemini'])
def test_mint_short_lived_voice_token(monkeypatch, provider):
    token_setup = {}

    async def post(client, url, *, headers, json):
        if provider == 'openai':
            assert url == 'https://api.openai.com/v1/realtime/client_secrets'
            assert headers['Authorization'] == 'Bearer fake-secret'
            assert json['expires_after']['seconds'] == 60
            session = json['session']
            assert session['instructions'] == 'Ask a question'
            assert session['audio']['input']['turn_detection']['type'] == 'semantic_vad'
            assert session['tools'] == [{'type': 'function', **TOOL}]
        else:
            assert url == 'https://generativelanguage.googleapis.com/v1beta/auth_tokens'
            assert headers['x-goog-api-key'] == 'fake-secret'
            assert json['uses'] == 1
            token_setup.update(json['bidiGenerateContentSetup'])
        return httpx.Response(200, request=httpx.Request('POST', url),
                              json={'value': 'session', 'name': 'auth_tokens/session', 'debug': headers})

    monkeypatch.setattr(httpx.AsyncClient, 'post', post)
    session = asyncio.run(create_session(provider, 'fake-secret', 'Ask a question', TOOL))
    assert 'fake-secret' not in str(session)
    if provider == 'openai':
        assert session['token'] == 'session'
    else:
        assert session['token'] == 'auth_tokens/session'
        setup = session['setup']
        assert token_setup == setup
        assert setup['model'] == 'models/gemini-4-live'
        assert setup['systemInstruction']['parts'][0]['text'] == 'Ask a question'
        assert setup['generationConfig']['responseModalities'] == ['AUDIO']
        assert setup['tools'][0]['functionDeclarations'][0]['parametersJsonSchema'] == TOOL['parameters']


@pytest.mark.parametrize(('status', 'body'), [(401, {'error': 'fake-secret'}), (200, {'name': 'fake-secret'}),
                                              (200, {}), (200, {'name': ''})])
def test_provider_failures_never_echo_credentials(monkeypatch, status, body):
    async def post(client, url, **kwargs):
        return httpx.Response(status, request=httpx.Request('POST', url), json=body)

    monkeypatch.setattr(httpx.AsyncClient, 'post', post)
    with pytest.raises(ValueError, match='Could not start') as error:
        asyncio.run(create_session('gemini', 'fake-secret', 'hello', TOOL))
    assert 'fake-secret' not in str(error.value)

import pytest
from fastapi.testclient import TestClient

from career_agent import letter_import
from career_agent.api import create_app
from career_agent.apply_deck import enqueue_prep, execute_deck
from career_agent.deck_offline import fixture_with_letter
from career_agent.providers import ModelReply
from test_apply_deck import SCOPE, store

PATH = '/apply-deck/cover-letters/import'
SOURCE = """Dear Canopy,

As a Designer at Elm, I led two launches. I want to be a Designer at Canopy.
Your investment in urban forests caught my attention.

Robin Example"""
FILE = {'file': ('letter.txt', SOURCE, 'text/plain')}


def provider(monkeypatch, swaps):
    calls = []

    class Fake:
        def generate(self, messages, tools, system, *, stage, output_limit):
            calls.append(stage)
            return ModelReply([dict(type='tool_use', name='mark_swaps', input=dict(swaps=swaps))], cost=.006)

    monkeypatch.setattr(letter_import, 'create_provider', lambda *args, **kwargs: Fake())
    return calls


def test_letter_proposal_requires_confirmation_then_renders_without_more_model_calls(store, monkeypatch):
    calls = provider(monkeypatch, [
        dict(quote='Canopy', occurrence=1, token='company'),
        dict(quote='Canopy', occurrence=2, token='company'),
        dict(quote='Designer', occurrence=2, token='role'),
        dict(quote='Your investment in urban forests caught my attention.', occurrence=1, token='why_team'),
        dict(quote='Robin Example', occurrence=1, token='name'),
    ])
    with TestClient(create_app(store.app_path.parent)) as client:
        original = client.get('/profile/intake').json()['cover_template']
        result = client.post(PATH + '?detect=true', files=FILE)
        assert result.headers['cache-control'] == 'no-store'
        template = result.json()['template']
        assert template == ('Dear {company},\n\nAs a Designer at Elm, I led two launches. '
                            'I want to be a {role} at {company}.\n{why_team}\n\n{name}')
        assert result.json()['cost_usd'] == .006
        assert client.get('/profile/intake').json()['cover_template'] == original
        template = template.replace('Dear', 'Hello')
        client.post('/apply-deck/intake', json=dict(id='template', value=template)).raise_for_status()
        assert client.get('/profile/intake').json()['cover_template'] == template
        enqueue_prep(store, SCOPE, 1)
        card = execute_deck(store, store.claim(), reader=fixture_with_letter)
        assert card['letter'].startswith('Hello Example Studio,\n\nAs a Designer at Elm')
        assert f"I want to be a {card['job']['title']} at Example Studio." in card['letter']
        assert 'Example Studio’s priorities' in card['letter']
        assert client.get('/apply-deck/1/manual-materials').json()['letter'] == card['letter']
        assert calls == ['interview']


@pytest.mark.parametrize('bad', [
    dict(quote='Invented text', occurrence=1, token='company'),
    dict(quote='Canopy', occurrence=3, token='company'),
    dict(quote='Dear Canopy', occurrence=1, token='why_team'),
    dict(quote='Canopy', occurrence=1, token='unknown'),
])
def test_invalid_swaps_preserve_original_without_retry(store, monkeypatch, bad):
    calls = provider(monkeypatch, [dict(quote='Canopy', occurrence=1, token='company'), bad])
    with TestClient(create_app(store.app_path.parent)) as client:
        response = client.post(PATH + '?detect=true', files=FILE).json()
        assert response['warning']
        assert response['template'] == SOURCE
        assert calls == ['interview']


def test_letter_manual_mode_and_invalid_uploads_skip_ai(store, monkeypatch):
    calls = provider(monkeypatch, [])
    with TestClient(create_app(store.app_path.parent)) as client:
        assert client.post(PATH, files=FILE).json()['template'] == SOURCE
        for file in [('letter.pdf', 'not a pdf'), ('letter.txt', 'a' * 12001), ('letter.exe', SOURCE)]:
            assert client.post(PATH + '?detect=true', files={'file': file}).status_code == 422
        assert not calls

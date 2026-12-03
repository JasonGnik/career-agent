import json
import subprocess
from pathlib import Path

import pytest

from career_agent import codex_provider, providers
from career_agent.config import readiness, settings
from career_agent.deck_browser import submit_enabled
from career_agent.finder.runtime import live_status
from career_agent.store import Store


@pytest.fixture
def config(monkeypatch):
    monkeypatch.setenv('CAREER_CONFIG_ENV_ONLY', '1')
    for key in settings():
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '1')


def test_default_provider_is_anthropic(config, monkeypatch, tmp_path):
    assert settings()['CAREER_MODEL_PROVIDER'] == 'anthropic'
    assert 'Anthropic API key' in readiness(require_search=False)['missing']
    monkeypatch.setattr(providers, 'AnthropicProvider', lambda *args, **kwargs: 'anthropic constructor')
    assert providers.create_provider(Store(tmp_path), 'one', 'run') == 'anthropic constructor'


def test_codex_reply_uses_existing_tool_blocks_and_subscription_trace(config, monkeypatch, tmp_path):
    monkeypatch.setenv('CAREER_MODEL_PROVIDER', 'codex')
    monkeypatch.delenv('CAREER_ALLOW_SUBMIT', raising=False)
    monkeypatch.setattr(codex_provider.shutil, 'which', lambda _: '/fake/codex')

    def run(command, **options):
        if command[1:] == ['login', 'status']:
            return subprocess.CompletedProcess(command, 0, '', 'Logged in using ChatGPT')
        assert command[1] == 'exec'
        assert command[command.index('--sandbox') + 1] == 'read-only'
        assert '--ephemeral' in command and '--ignore-user-config' in command and 'shell_tool' in command
        assert not {'ANTHROPIC_API_KEY', 'OPENAI_API_KEY'} & options['env'].keys()
        schema = json.loads(Path(command[command.index('--output-schema') + 1]).read_text())
        assert schema['properties']['tool']['enum'] == ['judge']
        Path(command[command.index('-o') + 1]).write_text(
            json.dumps({'tool': 'judge', 'content': json.dumps({'score': 4})}))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(codex_provider.subprocess, 'run', run)
    assert readiness(require_search=False)['ready']
    assert live_status({'lever'})['ready']
    store = Store(tmp_path)
    provider = providers.create_provider(store, 'one', 'run', search_required=False)
    reply = provider.generate([], [{'name': 'judge', 'input_schema': {'type': 'object'}}], 'Judge.', stage='rubric')
    assert reply.blocks == [{'type': 'tool_use', 'id': reply.blocks[0]['id'], 'name': 'judge', 'input': {'score': 4}}]
    assert reply.blocks[0]['id'] and reply.stop_reason == 'tool_use' and reply.cost == 0
    usage = next(event['payload'] for event in store.events('one', 'run') if event['kind'] == 'usage')
    assert usage['provider'] == 'codex' and usage['billing'] == 'chatgpt_subscription'
    assert usage['estimated_usd'] == 0 and not submit_enabled()


@pytest.mark.parametrize('installed', [False, True])
def test_codex_missing_or_signed_out_explains_setup(config, monkeypatch, tmp_path, installed):
    monkeypatch.setenv('CAREER_MODEL_PROVIDER', 'codex')
    monkeypatch.setattr(codex_provider.shutil, 'which', lambda _: '/fake/codex' if installed else None)

    def signed_out(command, **kwargs):
        assert command[1:] == ['login', 'status']
        return subprocess.CompletedProcess(command, 1, '', '')

    monkeypatch.setattr(codex_provider.subprocess, 'run', signed_out)
    with pytest.raises(ValueError, match='Install Codex CLI and run codex login --device-auth'):
        provider = providers.create_provider(Store(tmp_path), 'one', 'run', search_required=False)
        provider.generate([], [], 'Write a reply.')


def test_codex_rejects_anthropic_search_without_switching(config, monkeypatch, tmp_path):
    monkeypatch.setenv('CAREER_MODEL_PROVIDER', 'codex')
    monkeypatch.setenv('CAREER_SEARCH_PROVIDER', 'anthropic')
    monkeypatch.setattr(codex_provider.shutil, 'which', lambda _: '/fake/codex')
    monkeypatch.setattr(providers, 'AnthropicProvider', lambda *a, **kw: pytest.fail('Switched to Anthropic'))
    store = Store(tmp_path)
    with pytest.raises(ValueError, match='Anthropic server-side search requires'):
        providers.create_provider(store, 'one', 'run', search_required=True)
    assert readiness()['model'] == 'Codex CLI'
    provider = providers.create_provider(store, 'one', 'run', search_required=False)
    assert isinstance(provider, codex_provider.CodexProvider)
    with pytest.raises(ValueError, match='Server-side search tools require'):
        provider.generate([], [{'type': 'web_search_20250305', 'name': 'web_search'}], '')


@pytest.mark.parametrize('selected,replacement', [('anthropic', 'codex'), ('codex', 'anthropic')])
def test_existing_provider_stops_after_selection_changes(config, monkeypatch, tmp_path, selected, replacement):
    monkeypatch.setenv('CAREER_MODEL_PROVIDER', selected)
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'offline-fixture')
    for key in ('CAREER_RUN_CAP_USD', 'CAREER_TOTAL_CAP_USD', 'CAREER_INPUT_USD_PER_MTOK', 'CAREER_OUTPUT_USD_PER_MTOK'):
        monkeypatch.setenv(key, '1')
    monkeypatch.setattr(codex_provider.shutil, 'which', lambda _: '/fake/codex')
    provider = providers.create_provider(Store(tmp_path), 'one', 'run', search_required=False)
    monkeypatch.setenv('CAREER_MODEL_PROVIDER', replacement)
    with pytest.raises(providers.BudgetStop, match='Model provider changed'):
        provider.generate([], [], 'Offline fixture.')

import json
import subprocess
from datetime import datetime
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
    assert 'Anthropic API key' in readiness()['missing']
    monkeypatch.setattr(providers, 'AnthropicProvider', lambda *args, **kwargs: 'anthropic constructor')
    assert providers.create_provider(Store(tmp_path), 'one', 'run') == 'anthropic constructor'


@pytest.mark.parametrize('stage, override', [
    ('rubric', None), ('application_navigation', 'gpt-test-1'), ('application_answer_judgment', None),
])
def test_codex_reply_uses_existing_tool_blocks_and_subscription_trace(config, monkeypatch, tmp_path, stage, override):
    monkeypatch.setenv('CAREER_MODEL_PROVIDER', 'codex')
    if override:
        monkeypatch.setenv('CAREER_CODEX_MODEL', override)
    model = override or 'gpt-6-luna'
    monkeypatch.delenv('CAREER_ALLOW_SUBMIT', raising=False)
    monkeypatch.setattr(codex_provider.shutil, 'which', lambda _: '/fake/codex')

    def run(command, **options):
        if command[1:] == ['login', 'status']:
            return subprocess.CompletedProcess(command, 0, '', 'Logged in using ChatGPT')
        assert command[1] == 'exec' and '--json' in command
        assert command[command.index('-m') + 1] == model
        assert 'model_reasoning_effort="medium"' in command
        assert command[command.index('--sandbox') + 1] == 'read-only'
        assert '--ephemeral' in command and '--ignore-user-config' in command and 'shell_tool' in command
        assert not {'ANTHROPIC_API_KEY', 'OPENAI_API_KEY'} & options['env'].keys()
        schema = json.loads(Path(command[command.index('--output-schema') + 1]).read_text())
        assert schema['properties']['tool']['enum'] == ['judge']
        Path(command[command.index('-o') + 1]).write_text(
            json.dumps({'tool': 'judge', 'content': json.dumps({'score': 4})}))
        usage = dict(input_tokens=21000, output_tokens=600, cached_input_tokens=9856, reasoning_output_tokens=72)
        return subprocess.CompletedProcess(command, 0, json.dumps(dict(type='turn.completed', usage=usage)))

    monkeypatch.setattr(codex_provider.subprocess, 'run', run)
    assert readiness()['ready']
    assert live_status()['ready']
    store = Store(tmp_path)
    provider = providers.create_provider(store, 'one', 'run')
    reply = provider.generate([], [{'name': 'judge', 'input_schema': {'type': 'object'}}], 'Judge.', stage=stage)
    assert reply.blocks == [{'type': 'tool_use', 'id': reply.blocks[0]['id'], 'name': 'judge', 'input': {'score': 4}}]
    assert reply.blocks[0]['id'] and reply.stop_reason == 'tool_use' and reply.cost == 0
    usage = next(event['payload'] for event in store.events('one', 'run') if event['kind'] == 'usage')
    assert usage['provider'] == 'codex' and usage['billing'] == 'chatgpt_subscription'
    assert usage['input_tokens'] == reply.input_tokens == 21000
    assert usage['output_tokens'] == reply.output_tokens == 600
    assert usage['cached_input_tokens'] == 9856
    assert usage['reasoning_output_tokens'] == 72
    assert usage['reasoning_effort'] == 'medium' and usage['stage'] == stage
    assert usage['model'] == model
    assert 'estimated_usd' not in usage and not submit_enabled()


def test_claude_reports_usage_and_does_not_treat_text_as_errors(config, monkeypatch, tmp_path):
    monkeypatch.setenv('CAREER_MODEL_PROVIDER', 'claude')
    monkeypatch.setattr(codex_provider.shutil, 'which', lambda _: '/fake/claude')

    def run(command, **options):
        if command[1:] == ['auth', 'status']:
            return subprocess.CompletedProcess(command, 0, '{"loggedIn":true,"authMethod":"claude.ai"}')
        usage = dict(input_tokens=400, output_tokens=100, cache_read_input_tokens=500, cache_creation_input_tokens=150)
        reply = dict(tool='', content='I fixed rate limit errors.')
        response = dict(is_error=False, structured_output=reply, usage=usage, modelUsage={'claude-test': {}})
        return subprocess.CompletedProcess(command, 0, json.dumps(response))

    monkeypatch.setattr(subprocess, 'run', run)
    store = Store(tmp_path)
    reply = providers.create_provider(store, 'one', 'run').generate([], [], 'Draft.')
    assert reply.blocks[0]['text'] == 'I fixed rate limit errors.'
    assert reply.input_tokens == 400 and reply.output_tokens == 100
    assert reply.cache_read_input_tokens == 500 and reply.cache_creation_input_tokens == 150
    usage = next(event['payload'] for event in store.events('one', 'run') if event['kind'] == 'usage')
    assert usage['model'] == 'claude-test' and usage['provider'] == 'claude'
    assert 'estimated_usd' not in usage
    assert store.run_cost('one', 'run')['estimated_usd'] == 0


@pytest.mark.parametrize('provider, message, delay', [
    ('codex', 'HTTP 429 Too Many Requests. Retry-After: 17', 17),
    ('codex', 'usage_limit_reached', 18000),
    ('codex', 'You’ve hit your usage limit. Try again at 5:01 PM.', 3660),
    ('codex', 'You’ve hit your usage limit. Try again at Dec 15th, 2026 4:30 PM.', 174600),
    ('claude', 'rate_limit_error', None),
    ('claude', 'You’ve hit your limit · resets 6pm (UTC)', 7200),
    ('claude', 'Weekly limit exceeded', 604800),
    ('claude', 'Weekly limit · resets Dec 15 at 4pm (UTC)', 172800),
    ('claude', 'Rate limit. Try again in 2 minutes.', 120),
])
def test_cli_limit_signals_worker_without_exposing_diagnostics(config, monkeypatch, tmp_path, provider, message, delay):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 13, 16, tzinfo=tz)

    def run(command, **options):
        if command[1:] == ['login', 'status']:
            return subprocess.CompletedProcess(command, 0, '', 'Logged in using ChatGPT')
        if command[1:] == ['auth', 'status']:
            return subprocess.CompletedProcess(command, 0, '{"loggedIn":true,"authMethod":"claude.ai"}')
        if provider == 'claude':
            payload = dict(is_error=True, result=message, usage={}, account='private-value')
            return subprocess.CompletedProcess(command, 0, json.dumps(payload))
        error = dict(type='turn.failed', error={'message': message})
        return subprocess.CompletedProcess(command, 1, json.dumps(error), 'private-value')

    monkeypatch.setattr(codex_provider, 'datetime', Clock)
    monkeypatch.setenv('CAREER_MODEL_PROVIDER', provider)
    monkeypatch.setattr(codex_provider.shutil, 'which', lambda name: '/fake/' + name)
    monkeypatch.setattr(subprocess, 'run', run)
    store = Store(tmp_path)
    cli = providers.create_provider(store, 'one', 'run')
    with pytest.raises(providers.ProviderLimit) as error:
        cli.generate([], [], 'Draft.')
    assert error.value.retry_after == delay
    events = store.events('one', 'run')
    assert 'private-value' not in str(error.value) + json.dumps(events)
    assert len([e for e in events if e['kind'] == 'request_error']) == 1
    if provider == 'codex':
        usage, = [e['payload'] for e in events if e['kind'] == 'usage']
        assert 'input_tokens' not in usage and 'estimated_usd' not in usage

    monkeypatch.setattr(subprocess, 'run', lambda command, **kw: (
        run(command, **kw) if command[-1] == 'status' else subprocess.CompletedProcess(command, 1, '', 'Bad options')))
    with pytest.raises(RuntimeError):
        cli.generate([], [], 'Draft.')


@pytest.mark.parametrize('installed', [False, True])
def test_codex_missing_or_signed_out_explains_setup(config, monkeypatch, tmp_path, installed):
    monkeypatch.setenv('CAREER_MODEL_PROVIDER', 'codex')
    monkeypatch.setattr(codex_provider.shutil, 'which', lambda _: '/fake/codex' if installed else None)

    def signed_out(command, **kwargs):
        assert command[1:] == ['login', 'status']
        return subprocess.CompletedProcess(command, 1, '', '')

    monkeypatch.setattr(codex_provider.subprocess, 'run', signed_out)
    with pytest.raises(ValueError, match='Open Settings and connect Codex'):
        provider = providers.create_provider(Store(tmp_path), 'one', 'run')
        provider.generate([], [], 'Write a reply.')


def test_codex_rejects_anthropic_search_without_switching(config, monkeypatch, tmp_path):
    monkeypatch.setenv('CAREER_MODEL_PROVIDER', 'codex')
    monkeypatch.setattr(codex_provider.shutil, 'which', lambda _: '/fake/codex')
    monkeypatch.setattr(providers, 'AnthropicProvider', lambda *a, **kw: pytest.fail('Switched to Anthropic'))
    store = Store(tmp_path)
    assert readiness()['model'] == 'gpt-6-luna'
    provider = providers.create_provider(store, 'one', 'run')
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
    provider = providers.create_provider(Store(tmp_path), 'one', 'run')
    monkeypatch.setenv('CAREER_MODEL_PROVIDER', replacement)
    with pytest.raises(providers.BudgetStop, match='Model provider changed'):
        provider.generate([], [], 'Offline fixture.')


@pytest.mark.parametrize('failure', ['timeout', 'invalid_reply', 'failed_turn'])
def test_codex_records_only_app_usage_even_on_failure(config, monkeypatch, tmp_path, failure):
    monkeypatch.setenv('CAREER_MODEL_PROVIDER', 'codex')
    monkeypatch.setattr(codex_provider.shutil, 'which', lambda _: '/fake/codex')

    def run(command, **options):
        if command[1:] == ['login', 'status']:
            return subprocess.CompletedProcess(command, 0, '', 'Logged in using ChatGPT')
        usage = dict(input_tokens=40, cached_input_tokens=10, output_tokens=20, reasoning_output_tokens=5,
                     diagnostics='private-value')
        events = [dict(type='turn.started', model='reported-model', reasoning_effort='high'),
                  dict(type='turn.completed', usage=usage)]
        if failure == 'failed_turn':
            events.append(dict(type='turn.failed', error={'message': 'private-value'}))
        stdout = '\n'.join(map(json.dumps, events))
        if failure == 'timeout':
            raise subprocess.TimeoutExpired(command, 120, output=stdout.encode())
        Path(command[command.index('-o') + 1]).write_text('invalid')
        return subprocess.CompletedProcess(command, 0, stdout)

    monkeypatch.setattr(subprocess, 'run', run)
    store = Store(tmp_path)
    with store.db() as db:
        db.execute('INSERT INTO runs VALUES (?,?,?,?,?)',
                   ('run', 'one', 'running', json.dumps({'finder_id': 42}), datetime.now().isoformat()))
    provider = providers.create_provider(store, 'one', 'run')
    with pytest.raises(providers.ProviderTimeout if failure == 'timeout' else RuntimeError):
        provider.generate([], [], 'Draft.', stage='application_navigation')
    events = store.events('one', 'run')
    request, = [e['payload'] for e in events if e['kind'] == 'model_request']
    usage, = [e['payload'] for e in events if e['kind'] == 'usage']
    assert usage['call_id'] == request['call_id']
    assert usage['model'] == 'reported-model' and usage['reasoning_effort'] == 'high'
    assert usage['stage'] == 'application_navigation' and usage['application_job_id'] == 'finder-42'
    assert usage['input_tokens'] == 40 and usage['cached_input_tokens'] == 10
    assert usage['output_tokens'] == 20 and usage['reasoning_output_tokens'] == 5
    assert 'private-value' not in json.dumps(events)
    assert store.usage('one') == {'actual': 0, 'held': 0}


def test_required_answers_retry_invalid_json_once(config, monkeypatch, tmp_path):
    from career_agent.ats_schema import FormField
    from career_agent.claim_checker import metered_calls
    from career_agent.required_answers import draft_required

    monkeypatch.setenv('CAREER_MODEL_PROVIDER', 'codex')
    monkeypatch.setattr(codex_provider.shutil, 'which', lambda _: '/fake/codex')
    monkeypatch.setattr(codex_provider.CodexProvider, 'login', lambda *a, **kw: True)
    replies = iter(['{"answers":[{"answer":"two\nlines"}]}',
                    '{"answers":[{"field_id":"1","answer":"I like testing.","ask":""}]}'])
    monkeypatch.setattr(codex_provider.CodexProvider, 'invoke',
                        lambda *a: dict(tool='draft_required_answers', content=next(replies)))
    field = FormField(id='q', name='q', label='Which task do you prefer?', type='textarea',
                      raw_type='textarea', required=True)
    store = Store(tmp_path)
    answers = draft_required(metered_calls(store, 'one', 'run'), [field], {}, {}, {}, datetime.today().date())
    assert answers['q'].value == 'I like testing.' and answers['q'].needs_review
    assert sum(e['kind'] == 'usage' for e in store.events('one', 'run')) == 2

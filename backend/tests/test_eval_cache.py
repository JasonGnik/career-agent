"""Exercise the SDK boundary without making network requests."""
import json
from types import SimpleNamespace

import pytest

from career_agent.providers import AnthropicProvider
from career_agent.store import Store


@pytest.mark.parametrize('prefix_tokens', [2500, 6000])
def test_repeated_finder_prefix(tmp_path, monkeypatch, prefix_tokens):
    for key, value in dict(CAREER_CONFIG_ENV_ONLY='1', CAREER_MODEL_PROVIDER='anthropic', CAREER_PROMPT_CACHE='1',
                           CAREER_ALLOW_LIVE='1', CAREER_RUN_CAP_USD='1',
                           CAREER_TOTAL_CAP_USD='2', ANTHROPIC_API_KEY='fixture', CAREER_INPUT_USD_PER_MTOK='.10',
                           CAREER_OUTPUT_USD_PER_MTOK='.50').items():
        monkeypatch.setenv(key, value)
    counts, requests = [], []

    def count_tokens(**args):
        counts.append(args)
        return SimpleNamespace(input_tokens=prefix_tokens + 500 if 'posting_id' in str(args) else prefix_tokens)

    def create(**args):
        requests.append(args)
        return SimpleNamespace(content=[], usage=SimpleNamespace(input_tokens=prefix_tokens + 500, output_tokens=50))

    sdk = SimpleNamespace(messages=SimpleNamespace(count_tokens=count_tokens, create=create))
    monkeypatch.setattr('anthropic.Anthropic', lambda **_: sdk)
    store = Store(tmp_path)
    provider = AnthropicProvider(store, 'candidate', 'run', search_required=False)
    for i in range(10):
        content = json.dumps(dict(facts=['SQL ' * 4500], posting_id=i))
        provider.generate([dict(role='user', content=content)], [], 'Rate fit.')
    print(f'prefix_tokens={prefix_tokens} count_requests={len(counts)} generations={len(requests)}')
    assert len(requests) == 10
    assert sum('cache_control' in str(r) for r in requests) == (9 if prefix_tokens >= 4096 else 0)
    assert sum('posting_id' in str(c) for c in counts) == 10
    assert len(counts) == 11
    # A changed fact or an expired observation must earn a new measurement.
    for facts in ['CSS ' * 4500, 'SQL ' * 4500]:
        if facts.startswith('SQL'):
            from time import monotonic
            monkeypatch.setattr('career_agent.providers.time', SimpleNamespace(monotonic=lambda: monotonic() + 301))
        for i in range(2):
            content = json.dumps(dict(facts=[facts], posting_id=i))
            provider.generate([dict(role='user', content=content)], [], 'Rate fit.')
    assert len(counts) == 17

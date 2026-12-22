import json
from types import SimpleNamespace

import pytest
from career_agent import browser_source as browser


def test_connection_requires_owned_profile_and_local_endpoint(tmp_path, monkeypatch):
    root = tmp_path/'browser'; root.mkdir()
    connection = {'endpoint': browser.ENDPOINT, 'mode': 'headless', 'purpose': 'career-agent-only', 'pid': 123,
                  'profile': str(root/'profile')}
    profile = root / 'profile'
    monkeypatch.setattr(browser, '_process_args', lambda pid: f'Chrome --user-data-dir={profile} --remote-debugging-port=9223')
    path = root/'connection.json'; path.write_text(json.dumps(connection))
    assert browser._connection(root)['endpoint'] == browser.ENDPOINT
    for key, value in [('endpoint', 'http://example.com:9223'), ('profile', '/Users/person/Default'), ('purpose', 'other')]:
        path.write_text(json.dumps({**connection, key: value}))
        with pytest.raises(browser.BrowserStop): browser._connection(root)
    path.write_text(json.dumps(connection))
    monkeypatch.setattr(browser, '_process_args', lambda pid: f'Chrome --user-data-dir={profile}-other --remote-debugging-port=9223')
    with pytest.raises(browser.BrowserStop): browser._connection(root)


def test_windows_refuses_unverified_browser_without_ps(tmp_path, monkeypatch):
    connection = dict(endpoint=browser.ENDPOINT, mode='headless', purpose='career-agent-only',
                      pid=123, profile=str(tmp_path / 'profile'))
    (tmp_path / 'connection.json').write_text(json.dumps(connection), encoding='utf-8')
    monkeypatch.setattr(browser, 'os', SimpleNamespace(name='nt'))
    monkeypatch.setattr(browser.subprocess, 'run', lambda *a, **kw: pytest.fail('Unexpected process lookup'))
    with pytest.raises(browser.BrowserStop) as error:
        browser._connection(tmp_path)
    assert error.value.reason == 'browser_not_ready'

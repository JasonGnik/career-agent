import json
import pytest
from career_agent import browser_source as browser


def test_connection_requires_owned_profile_and_local_endpoint(tmp_path, monkeypatch):
    root = tmp_path/'browser'; root.mkdir()
    connection = {'endpoint': browser.ENDPOINT, 'mode': 'headless', 'purpose': 'career-agent-only', 'pid': 123,
                  'profile': str(root/'profile')}
    monkeypatch.setattr(browser.os, 'kill', lambda *args: None)
    monkeypatch.setattr(browser, '_process_args', lambda pid: f'Chrome --user-data-dir={root}/profile --remote-debugging-port=9223')
    path = root/'connection.json'; path.write_text(json.dumps(connection))
    assert browser._connection(root)['endpoint'] == browser.ENDPOINT
    for key, value in [('endpoint', 'http://example.com:9223'), ('profile', '/Users/person/Default'), ('purpose', 'other')]:
        path.write_text(json.dumps({**connection, key: value}))
        with pytest.raises(browser.BrowserStop): browser._connection(root)
    path.write_text(json.dumps(connection))
    monkeypatch.setattr(browser, '_process_args', lambda pid: f'Chrome --user-data-dir={root}/profile-other --remote-debugging-port=9223')
    with pytest.raises(browser.BrowserStop): browser._connection(root)

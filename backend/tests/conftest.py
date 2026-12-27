"""Offline suite boundary: local fixtures are allowed; public network is not."""
import ipaddress
import socket
from base64 import urlsafe_b64encode
from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest


@pytest.hookimpl(wrapper=True)
def pytest_collection(session):
    # Importing career_agent.api opens SQLite before fixtures run.
    with pytest.MonkeyPatch.context() as env:
        if hasattr(session.config, 'workerinput'):
            data = TemporaryDirectory()
            session.config.add_cleanup(data.cleanup)
            env.setenv('CAREER_DATA_DIR', data.name)
        return (yield)


def local(address):
    if isinstance(address, (str, bytes)):  # Unix-domain sockets / local drivers.
        return True
    host = address[0]
    if host == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@pytest.fixture(scope='session', autouse=True)
def offline_models(request):
    # Module-scoped profile fixtures also import documents. Operator-only live tests
    # retain their explicit environment; offline provider tests opt in with fakes.
    with pytest.MonkeyPatch.context() as env:
        if not any(item.get_closest_marker('live') for item in request.session.items):
            env.setenv('CAREER_ALLOW_LIVE', '0')
            env.delenv('CAREER_RUBRIC_CACHE', raising=False)
        yield


@pytest.fixture(autouse=True)
def offline_network(monkeypatch):
    original = socket.socket.connect
    original_ex = socket.socket.connect_ex
    def connect(sock, address):
        if not local(address):
            raise RuntimeError('Offline test blocked external network connection')
        return original(sock, address)
    def connect_ex(sock, address):
        if not local(address):
            raise RuntimeError('Offline test blocked external network connection')
        return original_ex(sock, address)
    monkeypatch.setattr(socket.socket, 'connect', connect)
    monkeypatch.setattr(socket.socket, 'connect_ex', connect_ex)


@pytest.fixture
def fake_gmail(monkeypatch):
    from career_agent.google_tools import GoogleTools

    messages, queries = {}, []

    def add(sender, subject, body, *, mime='text/plain', received=None):
        from email.utils import parseaddr
        domain = parseaddr(sender)[1].split('@')[-1]
        received = datetime.now(timezone.utc) if received is None else received
        messages[str(len(messages))] = dict(internalDate=str(int(received.timestamp() * 1000)), payload={
            'mimeType': 'multipart/alternative', 'headers': [{'name': 'From', 'value': sender},
                {'name': 'Received', 'value': 'from example.org by mx.google.com with ESMTPS'},
                {'name': 'Authentication-Results', 'value': f'mx.google.com; dmarc=pass header.from={domain}'},
                {'name': 'Subject', 'value': subject}], 'parts': [{'mimeType': mime,
                    'body': {'data': urlsafe_b64encode(body.encode()).decode().rstrip('=')}}]})

    def listing(**kwargs):
        queries.append(kwargs['q'])
        return SimpleNamespace(execute=lambda: {'messages': [{'id': key} for key in messages]})

    def factory(name, version):
        assert (name, version) == ('gmail', 'v1')
        api = SimpleNamespace(list=listing,
                              get=lambda id, **_: SimpleNamespace(execute=lambda: messages[id]))
        return SimpleNamespace(users=lambda: SimpleNamespace(messages=lambda: api))

    original = GoogleTools.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **{'service_factory': factory, **kwargs})

    monkeypatch.setattr(GoogleTools, '__init__', init)
    return SimpleNamespace(add=add, queries=queries, messages=messages)


@pytest.fixture(params=['direct', 'composio'])
def tracker_gmail(request, fake_gmail, tmp_path, monkeypatch):
    from career_agent.composio_gmail import ComposioGmail, MAILBOX
    from career_agent.google_tools import GoogleTools

    if request.param == 'direct':
        monkeypatch.setattr(GoogleTools, 'status', lambda self, **kw: {'connected': True})
    else:
        monkeypatch.setenv('COMPOSIO_API_KEY', 'fixture')
        monkeypatch.setenv('COMPOSIO_USER_ID', 'fixture')
        monkeypatch.setenv('COMPOSIO_GMAIL_AUTH_CONFIG_ID', 'fixture')
        GoogleTools(tmp_path).save_gmail(provider='composio', account=dict(id='fixture', user='fixture', config='fixture'))

        def proxy(self, path, body):
            assert path == '/tools/execute/proxy' and body['method'] == 'GET'
            endpoint = body['endpoint']
            if endpoint == MAILBOX + '/messages':
                fake_gmail.queries.extend(p['value'] for p in body['parameters'] if p['name'] == 'q')
                data = {'messages': [{'id': key} for key in fake_gmail.messages]}
            else:
                assert endpoint.startswith(MAILBOX + '/messages/')
                data = fake_gmail.messages[endpoint.rsplit('/', 1)[1]]
            return dict(status=200, data=data)

        monkeypatch.setattr(ComposioGmail, '_post', proxy)
    return fake_gmail


@pytest.fixture
def simulate_submit(monkeypatch):
    """Exercise offline employer responses without authorizing real submissions."""
    from career_agent import api, apply_deck, deck_browser, deck_workday, workday_guard

    def configure(enabled=True):
        for module in (api, apply_deck, deck_browser, deck_workday, workday_guard):
            monkeypatch.setattr(module, 'submit_enabled', lambda: enabled)

    return configure


@pytest.fixture
def checked_writing_only():
    """Use the citation-checked writer with unverified suggestions disabled."""
    import json

    def configure(store):
        path = store.app_path.parent / 'apply-profile.json'
        profile = json.loads(path.read_text())
        profile['answer_preferences'] = {'draft_unverified': False}
        path.write_text(json.dumps(profile))

    return configure

"""Offline suite boundary: local fixtures are allowed; public network is not."""
import ipaddress
import socket
import pytest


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
        env.setenv('CAREER_FINDER_DEMO_DELAY_MS', '0')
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

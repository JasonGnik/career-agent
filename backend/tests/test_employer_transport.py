from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

from playwright.sync_api import Error
import pytest

from career_agent.generic_application import guarded_page


@pytest.mark.parametrize('client', ['browser', 'request'])
def test_employer_transport_blocks_local_connections(client):
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(True)
            self.send_response(204)
            self.end_headers()

        def log_message(self, *_):
            pass

    with HTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            local = f'http://127.0.0.1:{server.server_port}/fixture'
            with guarded_page() as page:
                if client == 'browser':
                    page.route('**/*', lambda route: route.continue_())
                    page.route('https://employer.invalid/', lambda route: route.fulfill(
                        status=302, headers={'location': local}))
                try:
                    if client == 'browser':
                        page.goto('https://employer.invalid/', timeout=5000)
                    else:
                        page.context.request.get(local, timeout=5000)
                except Error:
                    pass
            assert not hits
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_employer_transport_dials_only_checked_addresses(monkeypatch):
    import socket
    from unittest.mock import Mock
    from career_agent.employer_network import connect_public

    peer = Mock()
    monkeypatch.setattr(socket, 'socket', lambda *args: peer)
    addresses = ['8.8.8.8']
    monkeypatch.setattr(socket, 'getaddrinfo', lambda *args, **kw: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 443)) for ip in addresses])
    assert connect_public('fixture.invalid') is peer
    peer.connect.assert_called_once_with(('8.8.8.8', 443))
    addresses.append('127.0.0.1')
    with pytest.raises(OSError):
        connect_public('fixture.invalid')
    peer.connect.assert_called_once()

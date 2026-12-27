"""Enforce public HTTPS at connect time. Chromium keeps TLS and certificate verification."""
import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
import re
import secrets
from select import select
import socket
from threading import Thread


def connect_public(host):
    records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    for *_, address in records:
        ip = ip_address(address[0])
        if not ip.is_global or ip.is_multicast:
            raise OSError('Non-public destination')
    for family, kind, proto, _, address in records:
        peer = socket.socket(family, kind, proto)
        try:
            peer.settimeout(8)
            peer.connect(address)
            return peer
        except OSError:
            peer.close()
    raise OSError('No reachable public address')


class Tunnel(BaseHTTPRequestHandler):
    timeout = 15

    def log_message(self, *_):
        pass

    def do_CONNECT(self):
        auth = self.headers.get('Proxy-Authorization', '').encode('latin1')
        if not secrets.compare_digest(auth, self.server.expected):
            self.send_response(407)
            self.send_header('Proxy-Authenticate', 'Basic realm="Employer"')
            self.end_headers()
            return
        target = re.fullmatch(r'([a-zA-Z0-9.-]{1,253}):443', self.path)
        if not target:
            self.send_error(403)
            return
        try:
            peer = connect_public(target[1])
        except (OSError, UnicodeError):
            self.send_error(502)
            return
        with peer:
            self.send_response_only(200)
            self.end_headers()
            client = self.connection
            while ready := select([client, peer], [], [], 90)[0]:
                for source in ready:
                    data = source.recv(65536)
                    if not data:
                        return
                    (peer if source is client else client).sendall(data)


@contextmanager
def employer_proxy():
    password = secrets.token_urlsafe()
    with ThreadingHTTPServer(('127.0.0.1', 0), Tunnel) as server:
        server.expected = b'Basic ' + base64.b64encode(f'app:{password}'.encode())
        thread = Thread(target=server.serve_forever, args=(.1,), daemon=True)
        thread.start()
        try:
            yield dict(server=f'http://127.0.0.1:{server.server_port}', username='app',
                       password=password, bypass='<-loopback>')
        finally:
            server.shutdown()
            thread.join()

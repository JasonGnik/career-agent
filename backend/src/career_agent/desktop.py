"""One loopback listener for the packaged UI and account gateway."""
import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
import socket
import sys
import threading
from pathlib import Path

import uvicorn
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles


class DesktopFiles(StaticFiles):
    def __init__(self, directory):
        super().__init__(directory=directory)
        self.scripts = {
            file.resolve(): ' '.join(
                "'sha256-" + base64.b64encode(hashlib.sha256(script).digest()).decode() + "'"
                for script in re.findall(rb'<script[^>]*>(.*?)</script>', file.read_bytes(), re.S) if script
            )
            for file in Path(directory).glob('*.html')
        }

    def file_response(self, full_path, stat_result, scope, status_code=200):
        response = super().file_response(full_path, stat_result, scope, status_code)
        scripts = self.scripts.get(Path(full_path), '')
        response.headers.update({
            'Content-Security-Policy': (
                f"default-src 'none'; script-src 'self' {scripts}; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; "
                "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
            ),
            'Referrer-Policy': 'no-referrer',
            'X-Content-Type-Options': 'nosniff',
            'X-Frame-Options': 'DENY',
        })
        return response


def desktop(api, web, key):
    files = DesktopFiles(web) if web else None

    async def handle(scope, receive, send):
        if scope['type'] == 'lifespan':
            return await api(scope, receive, send)
        if scope['type'] != 'http':
            return await send({'type': 'websocket.close'})
        headers = dict(scope['headers'])
        if not secrets.compare_digest(headers.get(b'x-career-desktop', b''), key.encode()):
            return await Response(status_code=403)(scope, receive, send)
        if files is None:
            return await api(scope, receive, send)
        path = scope['path']
        if path.startswith('/api/'):
            if not scope['raw_path'].startswith(b'/api/'):
                return await Response(status_code=400)(scope, receive, send)
            return await api(dict(scope, path=path[4:], raw_path=scope['raw_path'][4:]), receive, send)
        if path == '/':
            path = '/index.html'
        elif not Path(path).suffix:
            path = path.rstrip('/') + '.html'
        try:
            await files(dict(scope, path=path), receive, send)
        except HTTPException as exc:
            await Response(status_code=exc.status_code)(scope, receive, send)

    return handle


async def main():
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
        origin = f'http://127.0.0.1:{port}'
        os.environ.update(CAREER_WEB_ORIGIN=origin, CAREER_WEB_PORT=str(port), CAREER_API_PORT=str(port))
        key = secrets.token_hex(32)
        if len(sys.argv) == 1:
            from .api import create_app
            app = desktop(create_app(None), None, key)
        else:
            from .hosted import serve
            app = desktop(serve(), sys.argv[1], key)
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, proxy_headers=False, timeout_graceful_shutdown=4))

        def watch_parent():
            os.read(0, 1)
            server.should_exit = True

        threading.Thread(target=watch_parent, daemon=True).start()
        task = asyncio.create_task(server.serve(sockets=[listener]))
        while not server.started and not task.done():
            await asyncio.sleep(.01)
        if server.started:
            print(json.dumps(dict(origin=origin, key=key)), flush=True)
        await task


if __name__ == '__main__':
    asyncio.run(main())

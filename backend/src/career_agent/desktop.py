"""One loopback listener for the packaged UI and account gateway."""
import asyncio
import json
import os
import secrets
import socket
import sys
import threading
from pathlib import Path

import uvicorn
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles


def desktop(api, web, key):
    files = StaticFiles(directory=web) if web else None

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
            app = desktop(create_app(), None, key)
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

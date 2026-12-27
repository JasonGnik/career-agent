"""Authorize the standalone loopback API, including requests rewritten by Next."""
import os
import re
import secrets
import time

from fastapi import Request, Response
from fastapi.responses import JSONResponse


def protect_local_api(app):
    key = os.environ.pop('CAREER_LOCAL_KEY', '').encode()
    if not re.fullmatch(rb'[a-f0-9]{64}', key):
        key = None
    bootstrap = os.environ.pop('CAREER_LOCAL_BOOTSTRAP', '').encode()
    port = os.getenv('CAREER_WEB_PORT', '3000')
    cookie = f'career_local_{port}'
    session = None
    expires = time.monotonic() + 600
    attempts = 5

    @app.middleware('http')
    async def authorize(request: Request, call_next):
        nonlocal attempts, session
        if not key:
            return denied()
        if request.method != 'POST' or request.url.path != '/local/unlock':
            if (secrets.compare_digest(key, request.headers.get('x-career-desktop', '').encode())
                    or session and secrets.compare_digest(session.encode(), request.cookies.get(cookie, '').encode())):
                return await call_next(request)
            return denied()

        if (len(bootstrap) < 12 or not attempts or time.monotonic() >= expires
                or request.headers.get('origin') != f'http://127.0.0.1:{port}'):
            return denied()
        attempts -= 1
        if not secrets.compare_digest(bootstrap, request.headers.get('x-career-bootstrap', '').encode()):
            return denied()
        attempts = 0
        session = secrets.token_hex(32)
        response = Response(status_code=204, headers={'Cache-Control': 'no-store'})
        response.set_cookie(cookie, session, path='/api', httponly=True, samesite='lax')
        return response

    def denied():
        return JSONResponse({'detail': 'Local access required. Reopen the workspace with scripts/dev.py.'},
                            status_code=403, headers={'Cache-Control': 'no-store'})

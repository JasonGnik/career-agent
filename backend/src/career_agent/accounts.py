"""Local account registry and authenticated gateway to private workspace processes."""
import argparse
import asyncio
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .portable import export_profile, import_profile

COOKIE = 'career_session'
TTL = 12 * 3600


def account_path(root, name):
    if not isinstance(name, str) or not re.fullmatch('[a-z0-9][a-z0-9_-]{0,63}', name):
        raise ValueError('Use 1–64 lowercase letters, numbers, underscores or hyphens. Start with a letter or number.')
    directory = root / name
    if any(path.is_symlink() or path.is_junction() for path in (directory, directory / 'data', directory / 'credential')):
        raise ValueError('Invalid account directory.')
    return directory


def verify(directory, password, create):
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        raise ValueError('Use a password of 12–256 characters.')
    credential = directory / 'credential'
    if create:
        salt = secrets.token_bytes(16)
    else:
        if not credential.is_file():
            raise ValueError('Incorrect username or password.')
        saved = credential.read_bytes()
        salt = saved[:16]
    key = hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2)
    if create:
        directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            raise ValueError('That username is taken.') from None
        credential.write_bytes(salt + key)
        credential.chmod(0o600)
    elif not hmac.compare_digest(key, saved[16:]):
        raise ValueError('Incorrect username or password.')


@dataclass
class Session:
    name: str
    binding: str
    expires: float


class Workspace:
    def __init__(self, account, sockets):
        self.socket = sockets / secrets.token_hex(8) if sockets else None
        self.origin = 'http://localhost'
        self.key = None
        self.account = account
        self.lock = asyncio.Lock()
        self.processes = {}

    async def start(self, worker):
        async with self.lock:
            env = dict(os.environ, CAREER_DATA_DIR=str(self.account / 'data'), CAREER_ISOLATED_PROFILE='1',
                       PYTHONDONTWRITEBYTECODE='1')
            for key in ('SUPABASE_URL', 'SUPABASE_PUBLISHABLE_KEY', 'CAREER_ALLOW_SUBMIT', 'CAREER_CONFIG_ENV_ONLY',
                        'COMPOSIO_API_KEY', 'COMPOSIO_USER_ID', 'COMPOSIO_GMAIL_AUTH_CONFIG_ID',
                        'CAREER_WORKDAY_LINK_FILE', 'CAREER_SECURITY_CODE_FILE', 'CAREER_LOCAL_BOOTSTRAP', 'CAREER_LOCAL_KEY'):
                env.pop(key, None)
            if not self.socket:
                env['CAREER_DESKTOP'] = '1'
            commands = {'api': ['uvicorn', 'career_agent.api:app', '--uds', str(self.socket), '--no-access-log']
                        if self.socket else ['career_agent.desktop']}
            if worker:
                commands['worker'] = ['career_agent.worker']
            for name, command in commands.items():
                if name in self.processes and self.processes[name].returncode is None:
                    continue
                endpoint = name == 'api' and not self.socket
                if name == 'api' and self.socket:
                    self.socket.unlink(missing_ok=True)
                    self.key = secrets.token_hex(32)
                flags = [] if self.socket else ['-I', '-B', '-X', 'utf8']
                process = await asyncio.create_subprocess_exec(
                    sys.executable, *flags, '-m', *command,
                    env=dict(env, CAREER_LOCAL_KEY=self.key) if name == 'api' and self.socket else env,
                    stdin=asyncio.subprocess.PIPE if endpoint else asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE if endpoint else None,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
                )
                self.processes[name] = process
                if endpoint:
                    try:
                        ready = json.loads(await asyncio.wait_for(process.stdout.readline(), 60))
                        self.origin, self.key = ready['origin'], ready['key']
                    except (TimeoutError, ValueError, KeyError):
                        await self.close()
                        raise HTTPException(503, 'Workspace failed to start. Reopen the app and retry.') from None
                elif name == 'api':
                    for _ in range(1200):
                        if self.socket.exists():
                            break
                        if process.returncode is not None:
                            raise HTTPException(503, 'Workspace failed to start.')
                        await asyncio.sleep(.1)
                    else:
                        await self.close()
                        raise HTTPException(503, 'Workspace startup timed out.')

    async def forward(self, request, worker):
        await self.start(worker)
        transport = httpx.AsyncHTTPTransport(uds=str(self.socket), retries=2) if self.socket else None
        headers = {k: v for k, v in request.headers.items() if k in ('content-type', 'accept', 'if-match')}
        if self.key:
            headers['x-career-desktop'] = self.key
        async with httpx.AsyncClient(transport=transport, timeout=600, trust_env=False) as client:
            url = httpx.URL(self.origin).copy_with(raw_path=request.scope['raw_path']).copy_with(query=request.scope['query_string'])
            result = await client.request(request.method, url, headers=headers, content=await request.body())
        return Response(result.content, result.status_code, headers={
            k: v for k, v in result.headers.items() if k in ('content-type', 'content-disposition', 'etag')})

    async def close(self):
        for process in self.processes.values():
            if process.returncode is None:
                if process.stdin:
                    process.stdin.close()
                else:
                    process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), 5)
                except TimeoutError:
                    process.kill()
                    await process.wait()


def gateway(root, *, worker=True):
    sessions = {}
    workspaces = {}
    hashing = asyncio.Semaphore(2)
    failures = {}

    @asynccontextmanager
    async def lifespan(app):
        with tempfile.TemporaryDirectory(dir='/tmp', prefix='career-') as folder:
            app.state.sockets = Path(folder)
            try:
                yield
            finally:
                await asyncio.gather(*(space.close() for space in workspaces.values()))

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', 'testserver'])
    origins = {f'http://{host}:{os.getenv("CAREER_WEB_PORT", "3000")}' for host in ('127.0.0.1', 'localhost')}

    @app.middleware('http')
    async def local_only(request, call_next):
        origin = request.headers.get('origin')
        if ((origin and origin not in origins) or request.headers.get('sec-fetch-site') in ('cross-site', 'same-site')):
            return Response(status_code=403)
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        return response

    def current(request):
        token = request.cookies.get(COOKIE)
        session = sessions.get(token)
        if not session or session.expires <= time.monotonic():
            sessions.pop(token, None)
            raise HTTPException(401, 'Sign in to continue.')
        return session

    @app.get('/account')
    async def account(request: Request):
        session = current(request)
        return {'name': session.name, 'binding': session.binding}

    @app.post('/account/{action}')
    async def authenticate(action: str, request: Request, response: Response):
        previous = request.cookies.get(COOKIE)
        if action == 'logout':
            if current(request).binding != request.headers.get('x-career-account'):
                raise HTTPException(409, 'Account changed. Reload this tab.')
            sessions.pop(previous)
            response.delete_cookie(COOKIE)
            return {}
        if action not in ('login', 'register') or request.headers.get('content-type') != 'application/json':
            raise HTTPException(400, 'Invalid sign-in request.')
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise HTTPException(400, 'Invalid sign-in request.')
            name = body.get('name')
            directory = account_path(root, name)
            attempts = [t for t in failures.get(name, []) if time.monotonic() - t < 60]
            if len(attempts) >= 8:
                raise HTTPException(429, 'Try again in one minute.')
            failures[name] = [*attempts, time.monotonic()]
            async with hashing:
                await asyncio.to_thread(verify, directory, body.get('password'), action == 'register')
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        failures.pop(name, None)
        sessions.pop(previous, None)
        token = secrets.token_urlsafe(32)
        session = Session(name, secrets.token_hex(16), time.monotonic() + TTL)
        sessions[token] = session
        response.set_cookie(COOKIE, token, httponly=True, samesite='strict', max_age=TTL)
        return {'name': name, 'binding': session.binding}

    @app.api_route('/{path:path}', methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD'])
    async def dispatch(path: str, request: Request):
        session = current(request)
        binding = request.headers.get('x-career-account')
        if request.method == 'GET' and not binding:
            binding = request.query_params.get('career_account')
        if binding != session.binding:
            raise HTTPException(409, 'Account changed. Reload this tab.')
        if session.name not in workspaces:
            workspaces[session.name] = Workspace(account_path(root, session.name), app.state.sockets)
        workspace = workspaces[session.name]
        return await workspace.forward(request, worker)

    return app


def serve():
    return gateway(Path(os.environ['CAREER_ACCOUNTS_DIR']))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('import', 'export'))
    parser.add_argument('name')
    parser.add_argument('archive', type=Path)
    args = parser.parse_args()
    try:
        directory = account_path(Path(os.environ['CAREER_ACCOUNTS_DIR']), args.name)
        create = args.action == 'import' and not directory.exists()
        password = getpass.getpass('Choose account password (12+ characters): ' if create else 'Account password: ')
        if create and password != getpass.getpass('Repeat password: '):
            parser.error('Passwords differ.')
        verify(directory, password, create)
        if args.action == 'import':
            print(import_profile(args.archive, directory / 'data'))
        else:
            print(export_profile(directory / 'data', args.archive))
    except (ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()

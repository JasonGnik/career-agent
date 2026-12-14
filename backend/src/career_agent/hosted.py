"""Single Render gateway. Only a verified Supabase user ID selects the workspace."""
import asyncio
import logging
import os
import secrets
import sqlite3
import tempfile
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from zipfile import BadZipFile

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from .accounts import Workspace, account_path
from .cloud import MAX_UPLOAD, Supabase, restore
from .portable import export_profile
from .store import Store

COOKIE = '__Host-career'
logger = logging.getLogger(__name__)


@dataclass
class Login:
    owner: str
    email: str
    bearer: str
    binding: str
    expires: float


class Tenant:
    def __init__(self, directory, sockets):
        self.data = directory / 'data'
        self.workspace = Workspace(directory, sockets)
        self.lock = asyncio.Lock()
        self.saved = None
        self.warning = False
        self.requests = 0

    def revision(self):
        version = []
        for name in (
            'application.db', 'application.db-wal', 'episodic.db', 'episodic.db-wal',
            'apply-profile.json', 'letter-template.md', 'finder-preferences.json'
        ):
            try:
                version.append((name, (self.data / name).stat().st_mtime_ns))
            except FileNotFoundError:
                pass
        return tuple(version)

    async def checkpoint(self, cloud, session):
        async with self.lock:
            version = self.revision()
            if version and self.saved != version:
                self.warning = True
                await cloud.save(session.owner, session.bearer, self.data)
                self.saved = version
                self.warning = False


def create_hosted(root, origin, public_api, cloud, *, worker=True):
    if not origin.startswith('https://') or not public_api.startswith('https://'):
        raise ValueError('Use HTTPS origins for the web and API services.')
    sessions = {}
    tickets = {}
    tenants = {}

    async def backup_loop():
        while True:
            await asyncio.sleep(120)
            active = {}
            for token, session in list(sessions.items()):
                if session.expires <= time.monotonic():
                    sessions.pop(token)
                else:
                    active[session.owner] = session
            for owner, tenant in list(tenants.items()):
                if owner not in active and not tenant.requests and not tenant.lock.locked():
                    async with tenant.workspace.lock:
                        if not tenant.requests:
                            await tenant.workspace.close()
            for owner, session in active.items():
                try:
                    await tenants[owner].checkpoint(cloud, session)
                except (HTTPException, httpx.HTTPError, ValueError, sqlite3.Error, OSError):
                    logger.warning('Private checkpoint deferred. Retrying on the next cycle.')

    @asynccontextmanager
    async def lifespan(app):
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            app.state.sockets = Path(tmp)
            backups = asyncio.create_task(backup_loop())
            try:
                yield
            finally:
                backups.cancel()
                await asyncio.gather(backups, return_exceptions=True)
                await asyncio.gather(*(t.workspace.close() for t in tenants.values()))

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware('http')
    async def browser_origin(request, call_next):
        if request.headers.get('origin', origin) != origin:
            return Response(status_code=403)
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        return response

    app.add_middleware(CORSMiddleware, allow_origins=[origin], allow_methods=['POST'], allow_headers=['Authorization', 'Content-Type'])

    @app.exception_handler(httpx.HTTPError)
    async def unavailable(request, error):
        return Response(status_code=503)

    def current(request, *, bind=True):
        session = sessions.get(request.cookies.get(COOKIE))
        if not session or session.expires <= time.monotonic():
            raise HTTPException(401, 'Sign in to continue.')
        binding = request.headers.get('x-career-account')
        if request.method == 'GET' and not binding:
            binding = request.query_params.get('career_account')
        if bind and binding != session.binding:
            raise HTTPException(409, 'Account changed. Reload this tab.')
        return session

    def status(session):
        tenant = tenants[session.owner]
        return {'name': session.email, 'binding': session.binding, 'needs_profile': not (tenant.data / 'application.db').exists(),
                'checkpoint_pending': tenant.warning}

    @app.get('/health')
    async def health():
        return {'status': 'ok'}

    @app.get('/account')
    async def account(request: Request):
        return status(current(request, bind=False))

    @app.post('/account/{action}')
    async def authenticate(action: str, request: Request, response: Response):
        token = request.cookies.get(COOKIE)
        if action == 'logout':
            login = current(request)
            sessions.pop(token, None)
            response.delete_cookie(COOKIE, secure=True, httponly=True, samesite='strict')
            try:
                await cloud.request('POST', '/auth/v1/logout?scope=local', login.bearer)
            except (HTTPException, httpx.HTTPError):
                logger.warning('Remote sign-out unavailable. Local session revoked.')
            return {}
        if action not in ('login', 'register') or request.headers.get('content-type') != 'application/json':
            raise HTTPException(400, 'Invalid account request.')
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, 'Invalid account request.') from None
        if not isinstance(body, dict):
            raise HTTPException(400, 'Invalid account request.')
        owner, bearer, ttl = await cloud.login(body.get('name'), body.get('password'), action == 'register')
        if owner not in tenants:
            tenants[owner] = Tenant(account_path(root, owner), app.state.sockets)
        tenant = tenants[owner]
        async with tenant.lock:
            await cloud.recover(owner, bearer, tenant.data)
        session = Login(owner, body['name'], bearer, secrets.token_hex(16), time.monotonic() + ttl)
        sessions.pop(token, None)
        key = secrets.token_urlsafe(32)
        sessions[key] = session
        response.set_cookie(COOKIE, key, max_age=ttl, httponly=True, secure=True, samesite='strict')
        return status(session)

    @app.post('/workspace/{action}')
    async def workspace(action: str, request: Request):
        login = current(request)
        tenant = tenants[login.owner]
        if action == 'start':
            async with tenant.lock:
                if not (tenant.data / 'application.db').exists():
                    await asyncio.to_thread(Store, tenant.data)
            return status(login)
        if action == 'save':
            try:
                await tenant.checkpoint(cloud, login)
            except ValueError as error:
                raise HTTPException(409, str(error)) from None
            return status(login)
        if action not in ('import', 'export'):
            raise HTTPException(404)
        for key, (_, _, expiry) in list(tickets.items()):
            if expiry <= time.monotonic():
                tickets.pop(key)
        code = secrets.token_urlsafe(32)
        tickets[code] = (request.cookies[COOKIE], action, time.monotonic() + 120)
        return {'url': public_api + '/transfer', 'ticket': code}

    @app.post('/transfer')
    async def transfer(request: Request):
        code = request.headers.get('authorization', '').removeprefix('Bearer ')
        token, action, expiry = tickets.pop(code, (None, None, 0))
        login = sessions.get(token)
        if not login or min(login.expires, expiry) <= time.monotonic():
            raise HTTPException(401, 'Transfer expired. Start again.')
        tenant = tenants[login.owner]
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'profile.careerprofile'
            try:
                async with tenant.lock:
                    if action == 'export':
                        await asyncio.to_thread(export_profile, tenant.data, archive)
                        return Response(archive.read_bytes(), media_type='application/octet-stream')
                    if tenant.data.exists() and any(tenant.data.iterdir()):
                        raise HTTPException(409, 'Import requires a new profile.')
                    with archive.open('xb') as output:
                        async for chunk in request.stream():
                            if output.tell() + len(chunk) > MAX_UPLOAD:
                                raise HTTPException(413, 'Profile exceeds 50 MB.')
                            output.write(chunk)
                    await asyncio.to_thread(restore, archive, tenant.data)
            except (ValueError, KeyError, TypeError, AttributeError, BadZipFile, sqlite3.Error) as error:
                raise HTTPException(422, 'Cannot verify this archive. Check the version and file integrity.') from error
            try:
                await tenant.checkpoint(cloud, login)
            except (HTTPException, httpx.HTTPError, ValueError, sqlite3.Error, OSError):
                tenant.warning = True
            return status(login)

    @app.api_route('/{path:path}', methods=['GET', 'POST', 'PATCH', 'PUT', 'DELETE'])
    async def dispatch(path: str, request: Request):
        session = current(request)
        tenant = tenants[session.owner]
        if not (tenant.data / 'application.db').is_file():
            raise HTTPException(409, 'Create or import your profile first.')
        if path.split('/')[0] not in {'profile', 'finder', 'apply-deck', 'documents', 'settings', 'tracker',
                                     'applications', 'state', 'preferences', 'feedback'} or '..' in path:
            raise HTTPException(404)
        if path.startswith('applications/') and request.method != 'GET' and not path.endswith('/events'):
            raise HTTPException(403, 'Hosted submission is disabled.')
        tenant.requests += 1
        try:
            return await tenant.workspace.forward(request, worker)
        finally:
            tenant.requests -= 1

    return app


def serve():
    cloud = Supabase(os.environ['SUPABASE_URL'], os.environ['SUPABASE_PUBLISHABLE_KEY'])
    return create_hosted(Path(os.environ['CAREER_ACCOUNTS_DIR']), os.environ['CAREER_WEB_ORIGIN'],
                         os.environ['CAREER_PUBLIC_API'], cloud)

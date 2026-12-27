"""Supabase account gateway. Only a verified Supabase user ID selects the workspace."""
import asyncio
import logging
import os
import secrets
import shutil
import sqlite3
import tempfile
import time
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from zipfile import BadZipFile

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from . import credentials
from .accounts import Workspace, account_path
from .cloud import MAX_UPLOAD, Supabase, restore
from .local_migration import legacy_accounts, migrate
from .portable import export_profile
from .store import Store

logger = logging.getLogger(__name__)
BACKUP_INTERVAL = 120
CHECKPOINT_ERRORS = (HTTPException, httpx.HTTPError, ValueError, sqlite3.Error, OSError)


class Tenant:
    def __init__(self, directory, sockets):
        self.data = directory / 'data'
        self.workspace = Workspace(directory, sockets)
        self.desktop = sockets is None
        self.lock = asyncio.Lock()
        self.saved = None
        self.warning = False
        self.requests = 0
        self.idle = asyncio.Event()
        self.idle.set()

    @contextmanager
    def using(self):
        self.requests += 1
        self.idle.clear()
        try:
            yield
        finally:
            self.requests -= 1
            if not self.requests:
                self.idle.set()

    def revision(self):
        version = []
        for name in (
            'application.db', 'application.db-wal', 'episodic.db', 'episodic.db-wal',
            'apply-profile.json', 'letter-template.md', 'finder-preferences.json', 'private/workday-accounts.json'
        ):
            try:
                version.append((name, (self.data / name).stat().st_mtime_ns))
            except FileNotFoundError:
                pass
        return tuple(version)

    async def stop(self):
        await self.idle.wait()
        async with self.lock, self.workspace.lock:
            await self.workspace.close()

    async def checkpoint(self, cloud, session, passphrase=None):
        async with self.lock:
            if self.desktop and not (passphrase or session.backup):
                return
            version = self.revision()
            if version and (passphrase or self.saved != version):
                self.warning = True
                await cloud.save(session, self.data, passphrase)
                self.saved = version
            self.warning = False


def create_hosted(root, origin, public_api, cloud, *, worker=True, legacy=None):
    desktop = legacy is not None
    cookie = 'career_desktop' if desktop else '__Host-career'
    if desktop and httpx.URL(origin).host != '127.0.0.1':
        raise ValueError('Desktop accounts require a loopback origin.')
    if not desktop and (not origin.startswith('https://') or not public_api.startswith('https://')):
        raise ValueError('Use HTTPS origins for the web and API services.')
    sessions = {}
    sign_in = asyncio.Lock()
    tickets = {}
    tenants = {}

    async def backup_loop():
        while True:
            await asyncio.sleep(BACKUP_INTERVAL)
            deferred = set()
            for token, session in list(sessions.items()):
                if token not in sessions or session.account_deleted:
                    continue
                if desktop and session.refresh and session.expires <= time.monotonic() + 180:
                    try:
                        await cloud.renew(session)
                    except HTTPException as error:
                        deferred.add(session.owner)
                        tenants[session.owner].warning = True
                        if error.status_code == 401:
                            sessions.pop(token, None)
                        continue
                if session.expires <= time.monotonic():
                    sessions.pop(token, None)
            active = {session.owner: session for session in sessions.values()}
            for owner, tenant in list(tenants.items()):
                if owner not in active and tenant.idle.is_set() and not tenant.lock.locked():
                    async with tenant.workspace.lock:
                        if tenant.idle.is_set() and all(session.owner != owner for session in sessions.values()):
                            await tenant.workspace.close()
            for owner, session in active.items():
                if session.erase_pending or owner in deferred or session not in sessions.values() or session.expires <= time.monotonic():
                    continue
                tenant = tenants[owner]
                with tenant.using():
                    try:
                        if desktop and (tenant.data / 'application.db').is_file():
                            await tenant.workspace.start(worker)
                        await tenant.checkpoint(cloud, session)
                    except CHECKPOINT_ERRORS:
                        logger.warning('Private checkpoint deferred. Retrying on the next cycle.')

    @asynccontextmanager
    async def lifespan(app):
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=None if desktop else '/tmp') as tmp:
            app.state.sockets = None if desktop else Path(tmp)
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
        session = sessions.get(request.cookies.get(cookie))
        if not session or (session.expires <= time.monotonic() and not (desktop and session.refresh)):
            raise HTTPException(401, 'Sign in to continue.')
        if session.erase_pending and request.url.path not in ('/account', '/account/erase'):
            if session.account_deleted or request.url.path != '/account/logout':
                raise HTTPException(409, 'Local erase incomplete. Retry in Settings.')
        binding = request.headers.get('x-career-account')
        if request.method == 'GET' and not binding:
            binding = request.query_params.get('career_account')
        if bind and binding != session.binding:
            raise HTTPException(409, 'Account changed. Reload this tab.')
        return session

    def status(session):
        tenant = tenants[session.owner]
        needs_profile = not (tenant.data / 'application.db').is_file()
        result = {'name': session.email, 'binding': session.binding, 'needs_profile': needs_profile,
                  'checkpoint_pending': tenant.warning}
        if desktop:
            result.update(backup_locked=session.backup_locked, backup_enabled=bool(session.backup),
                          erase_pending=session.erase_pending, account_deleted=session.account_deleted)
        if desktop and needs_profile:
            result['local_accounts'] = legacy_accounts(legacy)
        return result

    @app.get('/health')
    async def health():
        return {'status': 'ok'}

    @app.get('/account')
    async def account(request: Request):
        return status(current(request, bind=False))

    @app.post('/account/{action}')
    async def authenticate(action: str, request: Request, response: Response):
        token = request.cookies.get(cookie)
        if desktop and action == 'export':
            login = current(request)
            tenant = tenants[login.owner]
            with tempfile.TemporaryDirectory() as tmp:
                archive = Path(tmp) / 'profile.careerprofile'
                async with tenant.lock:
                    current(request)
                    try:
                        await asyncio.to_thread(export_profile, tenant.data, archive)
                    except (OSError, ValueError, sqlite3.Error):
                        raise HTTPException(409, 'Cannot export. Finish pending runs and check your attachments.') from None
                    return Response(archive.read_bytes(), media_type='application/octet-stream')
        erase = desktop and action in ('erase', 'delete-account')
        if erase or desktop and action == 'delete-backup':
            login = current(request)
            try:
                body = await request.json()
            except ValueError:
                body = None
            current(request)
            if not login.email or not isinstance(body, dict) or body.get('confirm') != login.email:
                raise HTTPException(400, 'Type your account email to confirm.')
            tenant = tenants[login.owner]
            if action == 'delete-backup':
                async with sign_in, tenant.lock:
                    current(request)
                    login.backup = None
                    tenant.warning = False
                    try:
                        await cloud.delete_backup(login.owner, login.bearer)
                    except (HTTPException, KeyError, ValueError, TypeError):
                        raise HTTPException(409, 'Automatic backup is off. Cloud deletion incomplete. Retry deletion.') from None
                    login.backup_locked = False
                    return status(login)
        if action == 'logout' or erase:
            login = current(request)
            response.delete_cookie(cookie, secure=not desktop, httponly=True, samesite='strict')
            if desktop:
                async with sign_in:
                    current(request)
                    tenant = tenants[login.owner]
                    if erase:
                        if action == 'delete-account' and login.backup:
                            raise HTTPException(409, 'Delete your cloud backup first, then retry.')
                        login.erase_pending = True
                        login.backup = None
                        try:
                            await asyncio.wait_for(tenant.stop(), timeout=30)
                            if action == 'delete-account':
                                try:
                                    await cloud.delete_account(login)
                                except HTTPException:
                                    login.erase_pending = False
                                    raise
                                login.account_deleted = True
                            data = account_path(root, login.owner) / 'data'
                            await asyncio.to_thread(credentials.erase, data)
                            await asyncio.to_thread(shutil.rmtree, data)
                        except (OSError, ValueError):
                            if action == 'delete-account' and not login.account_deleted:
                                login.erase_pending = False
                                raise HTTPException(409, 'Could not stop this workspace. Your account and local profile are intact.') from None
                            raise HTTPException(409, 'Local erase incomplete. Unlock your credential store and retry.') from None
                        sessions.pop(token, None)
                        tenants.pop(login.owner)
                    else:
                        sessions.pop(token, None)
                        await tenant.stop()
                        try:
                            await asyncio.wait_for(tenant.checkpoint(cloud, login), timeout=12)
                        except CHECKPOINT_ERRORS:
                            tenant.warning = True
                            logger.warning('Signed out with pending changes. Local copy retained.')
            else:
                sessions.pop(token, None)
            if login.account_deleted:
                return {'account_deleted': True}
            try:
                await cloud.request('POST', '/auth/v1/logout?scope=local', login.bearer)
            except (HTTPException, httpx.HTTPError):
                logger.warning('Remote sign-out unavailable. Local session revoked.')
            return {'checkpoint_pending': tenant.warning} if desktop else {}
        if desktop and action == 'start':
            return await workspace('start', request)
        if desktop and action in ('backup', 'restore'):
            login = current(request)
            tenant = tenants[login.owner]
            try:
                body = await request.json()
            except ValueError:
                body = {}
            phrase = body.get('passphrase') if isinstance(body, dict) else None
            if not isinstance(phrase, str) or not 16 <= len(phrase.strip()) <= 256:
                raise HTTPException(400, 'Use a separate backup passphrase of 16–256 characters.')
            try:
                if action == 'backup':
                    if login.backup_locked or not (tenant.data / 'application.db').exists():
                        raise HTTPException(409, 'Restore your backup first.')
                    async with sign_in:
                        current(request)
                        await tenant.checkpoint(cloud, login, phrase)
                else:
                    async with tenant.lock:
                        current(request)
                        if not login.backup_locked or (tenant.data / 'application.db').exists():
                            raise HTTPException(409, 'Restore requires an empty workspace.')
                        if not await cloud.recover(login.owner, login.bearer, tenant.data, phrase):
                            raise HTTPException(409, 'Backup changed. Sign in again.')
                        login.backup_locked = False
                        await tenant.workspace.start(worker)
            except (ValueError, KeyError, TypeError, BadZipFile, sqlite3.Error, OSError):
                raise HTTPException(409, 'Check your backup passphrase and try again. If a search is running, wait until it finishes.') from None
            return status(login)
        actions = ('login', 'register', 'google', 'migrate', 'forgot', 'reset') if desktop else ('login', 'register')
        if action not in actions or request.headers.get('content-type') != 'application/json':
            raise HTTPException(400, 'Invalid account request.')
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, 'Invalid account request.') from None
        if not isinstance(body, dict):
            raise HTTPException(400, 'Invalid account request.')
        if action == 'migrate':
            login = current(request)
            tenant = tenants[login.owner]
            if login.backup_locked:
                raise HTTPException(409, 'Restore your backup first.')
            async with tenant.lock:
                current(request)
                try:
                    await asyncio.to_thread(migrate, legacy, body.get('name'), body.get('password'), tenant.data)
                except ValueError as error:
                    raise HTTPException(400, str(error)) from None
                except (OSError, sqlite3.Error):
                    raise HTTPException(409, 'Close your old app and retry the import.') from None
                await tenant.workspace.start(worker)
            return status(login)
        if desktop:
            async with sign_in:
                if sessions:
                    raise HTTPException(409, 'Already signed in. Reload this window.')
                if action == 'forgot':
                    await cloud.request_code(body.get('name'))
                    return {}
                session = await cloud.authenticate(action, body)
                return await activate(session, token, response)
        session = await cloud.authenticate(action, body)
        return await activate(session, token, response)

    async def activate(session, token, response):
        owner = session.owner
        if owner not in tenants:
            tenants[owner] = Tenant(account_path(root, owner), app.state.sockets)
        tenant = tenants[owner]
        async with tenant.lock:
            try:
                ready = await cloud.recover(owner, session.bearer, tenant.data)
            except (ValueError, KeyError, TypeError, AttributeError, BadZipFile, sqlite3.Error, OSError):
                raise HTTPException(409, 'Could not verify your profile backup. Check for an update and retry.') from None
            if ready is None:
                if not desktop:
                    raise HTTPException(409, 'Use the desktop app to restore your encrypted backup.')
                session.backup_locked = True
            if desktop and ready is False and not legacy_accounts(legacy):
                await asyncio.to_thread(Store, tenant.data)
                ready = True
            if desktop and ready:
                await tenant.workspace.start(worker)
        ttl = None if desktop else int(session.expires - time.monotonic())
        sessions.pop(token, None)
        key = secrets.token_urlsafe(32)
        sessions[key] = session
        response.set_cookie(cookie, key, max_age=ttl, httponly=True, secure=not desktop, samesite='strict')
        return status(session)

    @app.post('/workspace/{action}')
    async def workspace(action: str, request: Request):
        login = current(request)
        tenant = tenants[login.owner]
        if login.backup_locked:
            raise HTTPException(409, 'Restore your backup first.')
        if action == 'start':
            async with tenant.lock:
                current(request)
                if not (tenant.data / 'application.db').exists():
                    await asyncio.to_thread(Store, tenant.data)
                if desktop:
                    await tenant.workspace.start(worker)
            return status(login)
        if action == 'save':
            if desktop and not login.backup:
                raise HTTPException(409, 'Choose a backup passphrase first.')
            try:
                await tenant.checkpoint(cloud, login)
            except ValueError as error:
                raise HTTPException(409, str(error)) from None
            return status(login)
        if desktop or action not in ('import', 'export'):
            raise HTTPException(404)
        for key, (_, _, expiry) in list(tickets.items()):
            if expiry <= time.monotonic():
                tickets.pop(key)
        code = secrets.token_urlsafe(32)
        tickets[code] = (request.cookies[cookie], action, time.monotonic() + 120)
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
            except CHECKPOINT_ERRORS:
                tenant.warning = True
            return status(login)

    @app.api_route('/{path:path}', methods=['GET', 'POST', 'PATCH', 'PUT', 'DELETE'])
    async def dispatch(path: str, request: Request):
        session = current(request)
        tenant = tenants[session.owner]
        if not (tenant.data / 'application.db').is_file():
            raise HTTPException(409, 'Create or import your profile first.')
        if '..' in path or not desktop and path.split('/')[0] not in {'profile', 'finder', 'apply-deck', 'documents', 'settings', 'tracker',
                                     'applications', 'state', 'preferences', 'feedback'}:
            raise HTTPException(404)
        if not desktop and path.startswith('applications/') and request.method != 'GET' and not path.endswith('/events'):
            raise HTTPException(403, 'Hosted submission is disabled.')
        with tenant.using():
            return await tenant.workspace.forward(request, worker)

    return app


def serve():
    desktop = os.getenv('CAREER_DESKTOP') == '1'
    legacy = None
    if desktop:
        legacy = Path(os.getenv('CAREER_LEGACY_ACCOUNTS_DIR', Path.home() / '.career-agent' / 'accounts'))
    cloud = Supabase(os.environ['SUPABASE_URL'], os.environ['SUPABASE_PUBLISHABLE_KEY'],
                     test=desktop and os.getenv('CAREER_DESKTOP_TEST') == '1')
    return create_hosted(Path(os.environ['CAREER_ACCOUNTS_DIR']), os.environ['CAREER_WEB_ORIGIN'],
                         None if desktop else os.environ['CAREER_PUBLIC_API'], cloud, legacy=legacy)

"""Owner-authorized Supabase profile checkpoints, without a service-role credential."""
import asyncio
import secrets
import sqlite3
import time
import tempfile
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import httpx
from fastapi import HTTPException

from .portable import DATABASES, digest, export_profile, import_profile

MAX_UPLOAD = 50_000_000
MANIFESTS = '/rest/v1/profile_snapshots'
OBJECTS = '/storage/v1/object/career-profiles'


def schema(path):
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        return dict(db.execute('select name,sql from sqlite_master'))


def validate_workspace(stage):
    from .deck_views import DeckViews
    from .finder.backlog import Backlog
    from .store import Store

    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp))
        Backlog(store, 'local-candidate')
        DeckViews(store, 'local-candidate')
        for name in DATABASES:
            expected = schema(Path(tmp) / name)
            actual = schema(stage / name)
            if any(key not in expected or expected[key] != sql for key, sql in actual.items()):
                raise ValueError('Unsupported database schema. Export with the current version.')


def restore(archive, data):
    if archive.stat().st_size > MAX_UPLOAD:
        raise ValueError('Profile exceeds the hosted 50 MB limit.')
    return import_profile(archive, data, validate=validate_workspace, max_bytes=1024**3)


UNAVAILABLE = 'Account service unavailable. Check your connection or ask the project owner to resume Supabase, then retry.'


@dataclass
class Login:
    owner: str
    email: str
    bearer: str
    binding: str
    expires: float
    refresh: str | None


class ConfirmationRequired(Exception):
    pass


class Supabase:
    def __init__(self, url, publishable_key, transport=None, *, test=False):
        loopback = test and httpx.URL(url).host == '127.0.0.1'
        if (not url.startswith('https://') and not loopback) or not publishable_key:
            raise ValueError('Configure the Supabase project URL and publishable key.')
        self.url = url.rstrip('/')
        self.key = publishable_key
        self.transport = transport

    async def request(self, method, path, token=None, **kwargs):
        headers = kwargs.pop('headers', {})
        headers['apikey'] = self.key
        if token:
            headers['Authorization'] = 'Bearer ' + token
        try:
            async with httpx.AsyncClient(base_url=self.url, transport=self.transport, timeout=90, trust_env=False) as client:
                if path.startswith('/auth/'):
                    kwargs['timeout'] = 12
                result = await client.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError:
            raise HTTPException(503, UNAVAILABLE) from None
        if result.is_success:
            return result
        if result.status_code >= 500 or result.status_code == 404:
            raise HTTPException(503, UNAVAILABLE)
        if result.status_code == 429:
            raise HTTPException(429, 'Too many attempts. Wait a minute, then retry.')
        if path.startswith('/auth/'):
            if path.endswith('grant_type=password') and b'email_not_confirmed' in result.content:
                raise ConfirmationRequired
            if path.endswith('/verify'):
                raise HTTPException(400, 'Invalid or expired code. Request a new code and try again.')
            raise HTTPException(401, 'Check your email, password and email confirmation.')
        raise HTTPException(503, 'Supabase could not access your private profile. Retry or check storage limits.')

    async def authenticate(self, action, body):
        email, password, code = body.get('name'), body.get('password'), body.get('token')
        if not isinstance(email, str) or '@' not in email or len(email) > 254:
            raise HTTPException(400, 'Enter your email address.')
        if action in ('register', 'login', 'reset') and (not isinstance(password, str) or not 12 <= len(password) <= 256):
            raise HTTPException(400, 'Enter a password of at least 12 characters.')
        if action == 'resend':
            await self.request('POST', '/auth/v1/resend', json={'email': email, 'type': 'signup'})
            return
        if action == 'recover':
            await self.request('POST', '/auth/v1/recover', json={'email': email})
            return
        if action in ('verify', 'reset'):
            if not isinstance(code, str) or not code.isdigit() or len(code) > 16:
                raise HTTPException(400, 'Enter the code from your email.')
            kind = 'recovery' if action == 'reset' else 'signup'
            result = await self.request('POST', '/auth/v1/verify', json={'email': email, 'token': code, 'type': kind})
        else:
            path = 'signup' if action == 'register' else 'token?grant_type=password'
            result = await self.request('POST', '/auth/v1/' + path, json={'email': email, 'password': password})
        auth = result.json()
        bearer = auth.get('access_token')
        if not bearer:
            raise ConfirmationRequired
        if action == 'reset':
            await self.request('PUT', '/auth/v1/user', bearer, json={'password': password})
            await self.request('POST', '/auth/v1/logout?scope=local', bearer)
            return
        user = (await self.request('GET', '/auth/v1/user', bearer)).json()
        return Login(str(UUID(user['id'])), user.get('email', email), bearer, secrets.token_hex(16),
                     time.monotonic() + min(3600, int(auth['expires_in'])), auth.get('refresh_token'))

    async def renew(self, login):
        result = await self.request('POST', '/auth/v1/token?grant_type=refresh_token', json={'refresh_token': login.refresh})
        auth = result.json()
        if str(UUID(auth['user']['id'])) != login.owner:
            raise HTTPException(401, 'Sign in again.')
        login.bearer = auth['access_token']
        login.refresh = auth['refresh_token']
        login.expires = time.monotonic() + int(auth['expires_in'])

    async def latest(self, owner, token):
        rows = (await self.request('GET', MANIFESTS, token, params={'user_id': 'eq.' + owner})).json()
        if rows and rows[0]['user_id'] != owner:
            raise HTTPException(403, 'Profile owner mismatch.')
        return rows[0] if rows else None

    async def recover(self, owner, token, data):
        if (data / 'application.db').is_file():
            return True
        saved = await self.latest(owner, token)
        if not saved:
            return False
        checksum = saved['sha256']
        path = f'/storage/v1/object/authenticated/career-profiles/{owner}/{checksum}.careerprofile'
        result = await self.request('GET', path, token)
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'copy.careerprofile'
            archive.write_bytes(result.content)
            if digest(archive) != checksum:
                raise HTTPException(503, 'Profile checksum mismatch. Recovery stopped.')
            await asyncio.to_thread(restore, archive, data)
        return True

    async def save(self, owner, token, data):
        previous = await self.latest(owner, token)
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'copy.careerprofile'
            counts = await asyncio.to_thread(export_profile, data, archive)
            if archive.stat().st_size > MAX_UPLOAD:
                raise ValueError('Cloud checkpoint exceeds the 50 MB limit.')
            checksum = digest(archive)
            if previous and previous['sha256'] == checksum:
                return previous
            object_name = f'{owner}/{checksum}.careerprofile'
            await self.request('POST', f'{OBJECTS}/{object_name}', token, content=archive.read_bytes(),
                               headers={'Content-Type': 'application/octet-stream', 'x-upsert': 'true'})
            saved = {'user_id': owner, 'sha256': checksum, 'counts': counts,
                     'saved_at': datetime.now(timezone.utc).isoformat()}
            await self.request('POST', MANIFESTS, token, json=saved,
                               headers={'Prefer': 'resolution=merge-duplicates,return=minimal'})
            if previous:
                await self.request('DELETE', OBJECTS, token,
                                   json={'prefixes': [f"{owner}/{previous['sha256']}.careerprofile"]})
            return saved

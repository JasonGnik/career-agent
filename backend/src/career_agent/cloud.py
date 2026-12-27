"""Owner-authorized Supabase profile checkpoints, without a service-role credential."""
import asyncio
import hashlib
import re
import secrets
import sqlite3
import time
import tempfile
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import httpx
from fastapi import HTTPException

from .backup import Backup
from .portable import DATABASES, export_profile, import_profile
from .workday_accounts import WorkdayVault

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


def restore(archive, data, accounts=None):
    if archive.stat().st_size > MAX_UPLOAD:
        raise ValueError('Profile exceeds the hosted 50 MB limit.')

    def install(stage):
        if accounts:
            WorkdayVault(stage).install(accounts, data)

    return import_profile(archive, data, validate=validate_workspace, max_bytes=1024**3, before_install=install)


UNAVAILABLE = 'Account service unavailable. Check your connection or ask the project owner to resume Supabase, then retry.'


@dataclass
class Login:
    owner: str
    email: str
    bearer: str
    binding: str
    expires: float
    refresh: str | None
    backup: Backup | None = field(default=None, repr=False)
    backup_locked: bool = False
    erase_pending: bool = False
    account_deleted: bool = False


def account_email(value):
    if not isinstance(value, str) or len(value) > 254 or not re.fullmatch(r'[^@\s]+@[^@\s]+', value):
        raise HTTPException(400, 'Enter your email address.')
    return value


def google_grant(body):
    match body:
        case {'id_token': str(token), 'nonce': str(nonce)} if len(body) == 2:
            if token.strip() and re.fullmatch(r'[A-Za-z0-9_-]{43}', nonce):
                return 'token?grant_type=id_token', {'provider': 'google', **body}
        case {'auth_code': str(code), 'code_verifier': str(verifier)} if len(body) == 2:
            if code and re.fullmatch(r'[A-Za-z0-9._~-]{43,128}', verifier):
                return 'token?grant_type=pkce', body
    raise HTTPException(400, 'Invalid Google sign-in. Try again.')


def google_email(user):
    match user:
        case {'app_metadata': {'provider': 'google'}, 'identities': [{'provider': 'google'}], 'email': str(email)} if email:
            return email
    raise HTTPException(403, 'Use the original sign-in method for this email or a different Google account.')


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
        if path == '/auth/v1/recover':
            if result.status_code in (400, 403, 404, 422):
                return result
            if result.status_code == 429:
                try:
                    if result.json().get('error_code') == 'over_email_send_rate_limit':
                        return result
                except (ValueError, AttributeError):
                    pass
        if result.status_code == 429:
            raise HTTPException(429, 'Too many attempts. Wait a minute, then retry.')
        if path == '/auth/v1/verify' and 400 <= result.status_code < 500:
            raise HTTPException(400, 'That code is incorrect or expired. Check the code or request a new one.')
        if result.status_code >= 500 or result.status_code == 404:
            raise HTTPException(503, UNAVAILABLE)
        if path.startswith('/auth/'):
            if path.endswith(('grant_type=pkce', 'grant_type=id_token')):
                raise HTTPException(401, 'Google sign-in expired or failed. Try again.')
            if path.endswith('/signup'):
                raise HTTPException(400, 'Could not create this account. If you already have one, sign in.')
            raise HTTPException(401, 'Incorrect email or password.')
        raise HTTPException(503, 'Supabase could not access your private profile. Retry or check storage limits.')

    async def request_code(self, name):
        await self.request('POST', '/auth/v1/recover', json={'email': account_email(name)})

    async def authenticate(self, action, body):
        if action == 'google':
            path, credentials = google_grant(body)
        else:
            email, password = account_email(body.get('name')), body.get('password')
            if not isinstance(password, str) or not 12 <= len(password) <= 256:
                raise HTTPException(400, 'Enter a password of at least 12 characters.')
            if action == 'reset':
                code = body.get('code')
                if not isinstance(code, str) or not re.fullmatch(r'[0-9]{6,10}', code):
                    raise HTTPException(400, 'Enter the code from your email.')
                path = 'verify'
                credentials = {'email': email, 'token': code, 'type': 'recovery'}
            else:
                path = 'signup' if action == 'register' else 'token?grant_type=password'
                credentials = {'email': email, 'password': password}
        result = await self.request('POST', '/auth/v1/' + path, json=credentials)
        auth = result.json()
        bearer = auth.get('access_token')
        if not bearer:
            raise HTTPException(503, 'Could not start a session. Try signing in again.')
        if action == 'reset':
            try:
                user = (await self.request('PUT', '/auth/v1/user', bearer, json={'password': password})).json()
            except HTTPException as error:
                if error.status_code == 503:
                    raise HTTPException(503, 'Could not confirm the change. Try signing in with your new password '
                                             'or request a new code.') from None
                if error.status_code == 429:
                    raise HTTPException(429, 'Too many attempts. Wait a minute, then request a new code.') from None
                raise HTTPException(400, 'Request a new code and choose a different password.') from None
        else:
            user = (await self.request('GET', '/auth/v1/user', bearer)).json()
        name = google_email(user) if action == 'google' else user.get('email', email)
        return Login(str(UUID(user['id'])), name, bearer, secrets.token_hex(16),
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

    async def download(self, owner, token, checksum):
        if not re.fullmatch('[0-9a-f]{64}', checksum):
            raise ValueError('Invalid backup reference.')
        path = f'/storage/v1/object/authenticated/career-profiles/{owner}/{checksum}.careerprofile'
        payload = (await self.request('GET', path, token)).content
        if len(payload) > MAX_UPLOAD or hashlib.sha256(payload).hexdigest() != checksum:
            raise HTTPException(503, 'Profile checksum mismatch. Recovery stopped.')
        return payload

    async def recover(self, owner, token, data, passphrase=None):
        if (data / 'application.db').is_file():
            return True
        saved = await self.latest(owner, token)
        if not saved or saved['counts'].get('deleted'):
            return False
        checksum = saved['sha256']
        encrypted = saved.get('counts', {}).get('encrypted')
        if encrypted and not passphrase:
            return None
        if passphrase and not encrypted:
            raise ValueError('Backup changed. Sign in again.')
        payload = await self.download(owner, token, checksum)
        accounts = None
        if encrypted:
            payload, accounts = await asyncio.to_thread(Backup.open, owner, passphrase, payload)
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'copy.careerprofile'
            archive.write_bytes(payload)
            await asyncio.to_thread(restore, archive, data, accounts)
        return True

    async def save(self, login, data, passphrase=None):
        owner, token = login.owner, login.bearer
        backup = login.backup
        checkpoint = backup.checksum if backup and not passphrase else None
        previous = await self.latest(owner, token)
        if checkpoint and (not previous or previous['sha256'] != checkpoint):
            raise ValueError('Backup changed on another device. Automatic backup paused.')
        prior_accounts = {}
        if previous and previous.get('counts', {}).get('encrypted') and not checkpoint:
            if not passphrase:
                raise ValueError('Use the desktop app to access this encrypted backup.')
            payload = await self.download(owner, token, previous['sha256'])
            _, prior_accounts = await asyncio.to_thread(Backup.open, owner, passphrase, payload)
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'copy.careerprofile'
            counts = await asyncio.to_thread(export_profile, data, archive, include_receipts=False)
            if archive.stat().st_size > MAX_UPLOAD:
                raise ValueError('Cloud checkpoint exceeds the 50 MB limit.')
            payload = archive.read_bytes()
            if passphrase:
                backup = await asyncio.to_thread(Backup, owner, passphrase)
            if backup:
                accounts = await asyncio.to_thread(WorkdayVault(data).snapshot)
                for host, record in prior_accounts.items():
                    if any(accounts.get(host, {}).get(k) != record[k] for k in ('email', 'password')):
                        raise HTTPException(409, 'The backup has different Workday passwords. Keep the original backup.')
                payload = await asyncio.to_thread(backup.seal, payload, accounts)
                counts = {'encrypted': True}
                if len(payload) > MAX_UPLOAD:
                    raise ValueError('Encrypted backup exceeds the 50 MB limit.')
            checksum = hashlib.sha256(payload).hexdigest()
            if previous and previous['sha256'] == checksum:
                return previous
            object_name = f'{owner}/{checksum}.careerprofile'
            await self.request('POST', f'{OBJECTS}/{object_name}', token, content=payload,
                               headers={'Content-Type': 'application/octet-stream', 'x-upsert': 'true'})
            if backup:
                await self.download(owner, token, checksum)
            saved = {'user_id': owner, 'sha256': checksum, 'counts': counts,
                     'saved_at': datetime.now(timezone.utc).isoformat()}
            if not previous and not backup:
                await self.request('POST', MANIFESTS, token, json=saved)
                return saved
            updated = await self.publish(owner, token, previous, saved)
            if not updated.json():
                if backup:
                    await self.request('DELETE', OBJECTS, token, json={'prefixes': [object_name]})
                raise ValueError('Backup changed on another device.')
            if backup:
                current = await self.latest(owner, token)
                if not current or current['sha256'] != checksum:
                    raise ValueError('Could not verify the saved backup.')
                backup.checksum = checksum
                backup.hosts = set(accounts)
                login.backup = backup
            if previous and not previous['counts'].get('deleted'):
                await self.request('DELETE', OBJECTS, token,
                                   json={'prefixes': [f"{owner}/{previous['sha256']}.careerprofile"]})
            return saved

    async def publish(self, owner, token, previous, saved):
        if previous:
            return await self.request('PATCH', MANIFESTS, token, json=saved,
                                      params={'user_id': 'eq.' + owner, 'sha256': 'eq.' + previous['sha256']},
                                      headers={'Prefer': 'return=representation'})
        return await self.request('POST', MANIFESTS, token, json=saved,
                                  headers={'Prefer': 'resolution=ignore-duplicates,return=representation'})

    async def delete_backup(self, owner, token):
        previous = await self.latest(owner, token)
        listing = '/storage/v1/object/list/career-profiles'
        query = {'prefix': owner + '/', 'limit': 1000}
        paths = []
        while True:
            page = dict(query, offset=len(paths))
            rows = (await self.request('POST', listing, token, json=page)).json()
            for row in rows:
                if not re.fullmatch(r'[0-9a-f]{64}\.careerprofile', row['name']):
                    raise HTTPException(409, 'Unexpected backup contents. Contact support.')
                paths.append(owner + '/' + row['name'])
            if len(rows) < query['limit']:
                break
            if len(paths) != len(set(paths)):
                raise HTTPException(409, 'Backup list changed. Retry deletion.')
        # The deployed table permits owner updates but no deletes. Retain only a deletion marker.
        marker = dict(user_id=owner, sha256=secrets.token_hex(32), counts={'deleted': True},
                      saved_at=datetime.now(timezone.utc).isoformat())
        if not (await self.publish(owner, token, previous, marker)).json():
            raise HTTPException(409, 'Backup changed on another device. Review and retry.')
        for index in range(0, len(paths), 1000):
            await self.request('DELETE', OBJECTS, token, json={'prefixes': paths[index:index + 1000]})
        if (await self.request('POST', listing, token, json=query)).json():
            raise HTTPException(409, 'Cloud files remain. Retry deletion.')

    async def delete_account(self, login):
        try:
            result = await self.request('POST', '/rest/v1/rpc/delete_my_account', login.bearer,
                                        json={'confirm_email': login.email}, timeout=15)
            receipt = result.json()
        except (HTTPException, ValueError):
            raise HTTPException(503, 'Could not verify account deletion. Your local profile is intact.') from None
        if receipt == 'delete_backup':
            raise HTTPException(409, 'Delete your cloud backup first, then retry.')
        if receipt == 'reauthenticate':
            raise HTTPException(409, 'Sign out and sign in again, then retry within ten minutes.')
        if receipt != 'deleted':
            raise HTTPException(409, 'Account deletion was not confirmed. Your local profile is intact.')

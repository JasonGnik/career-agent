"""Monid credentials for a local workspace and the native OAuth connection flow."""
import base64
import hashlib
from .file_io import lock_exclusive
import json
import os
import re
import secrets
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Lock
from time import time
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import Field, SecretStr, ValidationError

from . import credentials
from .models import StrictModel

API = 'https://api.monid.ai'
ISSUER = 'https://clerk.app.monid.ai'
TOKEN = ISSUER + '/oauth/token'
RESOURCE = API + '/v1'
TIMEOUT = 8


def environment_key():
    if os.getenv('CAREER_ISOLATED_PROFILE') != '1':
        return os.getenv('MONID_API_KEY', '').strip()
    return ''


def oauth_config():
    if os.getenv('CAREER_ISOLATED_PROFILE') == '1' or os.getenv('CAREER_CONFIG_ENV_ONLY') == '1':
        return None
    client_id = os.getenv('MONID_OAUTH_CLIENT_ID', '').strip()
    redirect = os.getenv('MONID_OAUTH_REDIRECT_URI', '').strip()
    try:
        uri = urlsplit(redirect)
        valid = (uri.scheme == 'http' and uri.hostname in ('localhost', '127.0.0.1')
                 and uri.port == int(os.getenv('CAREER_WEB_PORT', '3000'))
                 and not (uri.username or uri.password or uri.query or uri.fragment)
                 and uri.path == '/api/settings/monid/callback')
    except ValueError:
        return None
    return (client_id, redirect) if client_id and valid else None


def credential_path(root):
    return root / 'monid' / 'credential'


@contextmanager
def credential_lock(root):
    directory = credential_path(root).parent
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (directory / '.lock').open('a', encoding='utf-8') as lease:
        lock_exclusive(lease)
        yield


def saved_credential(root):
    if os.getenv('CAREER_CONFIG_ENV_ONLY') == '1':
        return {}
    try:
        path = credential_path(root)
        with credentials.locked(path):
            value = json.loads(credentials.read(path) or '{}')
            return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def store_credential(root, values):
    path = credential_path(root)
    with credentials.locked(path):
        credentials.write(path, json.dumps(values))


def valid_token(value):
    return isinstance(value, str) and bool(value) and value.isascii() and value.isprintable() and ' ' not in value


def exchange(client_id, data, refresh_token=None):
    fields = {'client_id': client_id, **data}
    if secret := os.getenv('MONID_OAUTH_CLIENT_SECRET'):
        fields['client_secret'] = secret
    result = httpx.post(TOKEN, data=fields, timeout=TIMEOUT)
    result.raise_for_status()
    reply = result.json()
    access = reply.get('access_token')
    refresh = reply.get('refresh_token', refresh_token)
    seconds = reply.get('expires_in')
    if (not valid_token(access) or not valid_token(refresh) or type(seconds) is not int or seconds <= 0
            or str(reply.get('token_type', '')).lower() != 'bearer'):
        raise ValueError('Invalid Monid OAuth response.')
    return {'access_token': access, 'refresh_token': refresh, 'expires_at': time() + seconds}


def monid_available():
    return os.getenv('CAREER_ISOLATED_PROFILE') != '1' or os.getenv('CAREER_DESKTOP') == '1'


def monid_connected(root):
    if not monid_available():
        return False
    if environment_key():
        return True
    saved = saved_credential(root)
    return bool(valid_token(saved.get('key')) or (oauth_config() and saved.get('workspace_id') and saved.get('refresh_token')))


def monid_headers(data_dir):
    """Resolve a server-only credential. Refresh rotating tokens before use."""
    if key := environment_key():
        return {'Authorization': 'Bearer ' + key}
    saved = saved_credential(data_dir)
    if valid_token(saved.get('key')):
        return {'Authorization': 'Bearer ' + saved['key']}
    config = oauth_config()
    if not config or not saved.get('workspace_id') or not saved.get('refresh_token'):
        return None
    if saved['expires_at'] <= time() + 30:
        try:
            tokens = exchange(config[0], {
                'grant_type': 'refresh_token', 'refresh_token': saved['refresh_token'],
            }, saved['refresh_token'])
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        with credential_lock(data_dir):
            if saved_credential(data_dir) != saved:
                return None
            saved.update(tokens)
            store_credential(data_dir, saved)
    return {'Authorization': 'Bearer ' + saved['access_token'], 'x-workspace-id': saved['workspace_id']}


class ConnectionCode(StrictModel):
    code: SecretStr = Field(min_length=1, max_length=256)


class WorkspaceChoice(StrictModel):
    workspace_id: str = Field(min_length=1, max_length=200)


@dataclass
class Consent:
    state: str
    verifier: str
    expires_at: float
    consumed: bool = False


def workspaces(token):
    result = httpx.get(RESOURCE + '/auth/workspaces', timeout=TIMEOUT,
                       headers={'Authorization': 'Bearer ' + token})
    result.raise_for_status()
    choices = []
    for row in result.json()['workspaces']:
        workspace_id = row.get('workspaceId')
        if valid_token(workspace_id) and len(workspace_id) <= 200:
            name = row.get('name') or row.get('slug') or workspace_id
            if isinstance(name, str):
                choices.append({'id': workspace_id, 'name': name[:200]})
    return choices


def monid_connection_router(root):
    router = APIRouter(prefix='/settings/monid')
    flow_lock = Lock()
    consent = None
    workspace_choice = None
    revision = 0

    def editable():
        if environment_key() or os.getenv('CAREER_CONFIG_ENV_ONLY') == '1':
            raise HTTPException(409, 'Monid is managed by this installation.')

    @router.get('')
    def state():
        managed = bool(environment_key()) or os.getenv('CAREER_CONFIG_ENV_ONLY') == '1'
        connected = monid_connected(root)
        with flow_lock:
            choices = workspace_choice[2] if workspace_choice and workspace_choice[0] > time() else []
        return {'connected': connected, 'managed': managed,
                'can_sign_in': bool(oauth_config()) and not managed, 'workspaces': choices}

    @router.post('/code')
    async def connect_code(request: Request):
        nonlocal consent, workspace_choice, revision
        editable()
        try:
            body = ConnectionCode.model_validate_json(await request.body())
        except ValidationError:
            raise HTTPException(422, 'Paste the connection code from Monid.') from None
        key = body.code.get_secret_value().strip()
        if not re.fullmatch(r'monid_live_[A-Za-z0-9_-]+', key):
            raise HTTPException(422, 'Copy the full connection code shown by Monid.')
        with flow_lock:
            revision += 1
            started = revision
            consent = workspace_choice = None
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT) as client:
                response = await client.post(RESOURCE + '/inspect', headers={'Authorization': 'Bearer ' + key},
                                             json={'provider': 'sft', 'endpoint': '/free/linkedin/search'})
        except httpx.HTTPError:
            raise HTTPException(502, 'Monid could not be reached. Try again.') from None
        if response.status_code in (401, 403):
            raise HTTPException(422, 'Monid did not accept that code. Check it or create a new one.')
        if response.status_code != 200:
            raise HTTPException(502, 'Monid could not verify the connection. Try again.')
        with flow_lock, credential_lock(root):
            if revision != started:
                raise HTTPException(409, 'Your Monid connection changed. Try connecting again.')
            store_credential(root, {'key': key})
        return state()

    @router.post('/authorize')
    def authorize():
        nonlocal consent, workspace_choice, revision
        editable()
        config = oauth_config()
        if not config:
            raise HTTPException(409, 'Monid sign-in is unavailable in this installation.')
        client_id, redirect = config
        pending = Consent(state=secrets.token_urlsafe(32), verifier=secrets.token_urlsafe(48), expires_at=time() + 600)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(pending.verifier.encode()).digest()).decode().rstrip('=')
        query = urlencode({'client_id': client_id, 'redirect_uri': redirect, 'response_type': 'code',
                           'scope': 'openid offline_access user:org:read', 'resource': RESOURCE,
                           'state': pending.state, 'code_challenge': challenge, 'code_challenge_method': 'S256'})
        with flow_lock:
            revision += 1
            consent, workspace_choice = pending, None
        return {'url': ISSUER + '/oauth/authorize?' + query}

    @router.get('/callback')
    def callback(request: Request):
        nonlocal consent, workspace_choice
        config = oauth_config()
        if not config or environment_key():
            raise HTTPException(409, 'Monid sign-in is unavailable in this installation.')
        client_id, redirect = config
        params = request.query_params
        result = 'failed'
        with flow_lock:
            pending = consent
            valid = (pending and not pending.consumed and pending.expires_at > time() and len(params.getlist('state')) == 1
                     and secrets.compare_digest(pending.state.encode(), params['state'].encode()))
            if valid:
                pending.consumed = True
        if valid and 'error' not in params and len(params.getlist('code')) == 1 and params['code']:
            try:
                tokens = exchange(client_id, {'grant_type': 'authorization_code', 'code': params['code'],
                                               'redirect_uri': redirect, 'code_verifier': pending.verifier,
                                               'resource': RESOURCE})
                choices = workspaces(tokens['access_token'])
            except (httpx.HTTPError, ValueError, KeyError, AttributeError, TypeError):
                choices = []
            with flow_lock:
                if consent is pending and len(choices) == 1:
                    with credential_lock(root):
                        store_credential(root, {**tokens, 'workspace_id': choices[0]['id']})
                    result = 'connected'
                elif consent is pending and choices:
                    workspace_choice = (time() + 600, tokens, choices)
                    result = 'workspace'
        destination = redirect.removesuffix('/api/settings/monid/callback') + '/settings?monid=' + result + '#monid'
        return RedirectResponse(destination, status_code=303, headers={'Referrer-Policy': 'no-referrer'})

    @router.post('/workspace')
    def select_workspace(body: WorkspaceChoice):
        nonlocal workspace_choice
        editable()
        with flow_lock:
            pending = workspace_choice
            if not pending or pending[0] <= time() or not any(row['id'] == body.workspace_id for row in pending[2]):
                raise HTTPException(409, 'Start Monid sign-in again to select a workspace.')
            with credential_lock(root):
                store_credential(root, {**pending[1], 'workspace_id': body.workspace_id})
            workspace_choice = None
        return state()

    @router.delete('')
    def disconnect():
        nonlocal consent, workspace_choice, revision
        editable()
        with flow_lock, credential_lock(root):
            revision += 1
            path = credential_path(root)
            with credentials.locked(path):
                credentials.delete(path)
            consent = workspace_choice = None
        return state()

    return router

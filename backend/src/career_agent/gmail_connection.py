"""Browser-initiated Gmail consent. Only a verified mailbox changes the active connection."""
import json
import re
from concurrent.futures import Future
from dataclasses import dataclass, field
from secrets import token_urlsafe
from threading import Event, Lock, Thread
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, UploadFile

from .composio_gmail import ComposioGmail
from .google_tools import connect, packaged_client, private_write, save_oauth_token

GmailProvider = Literal['direct', 'composio']
PENDING_COMPOSIO = {'INITIALIZING', 'INITIATED'}
AUTH_HOST = {'direct': 'accounts.google.com', 'composio': 'connect.composio.dev'}
SIGN_IN_SECONDS = 300
CLIENT_BYTES = 16 * 1024


@dataclass
class SignIn:
    provider: GmailProvider
    id: str = field(default_factory=lambda: token_urlsafe(24))
    url: Future = field(default_factory=Future)
    retired: Event = field(default_factory=Event)
    completed: Event = field(default_factory=Event)
    status: str = 'waiting'


def desktop_client(raw):
    installed = json.loads(raw)['installed']
    client_id, client_secret = installed['client_id'], installed['client_secret']
    if (not re.fullmatch(r'[A-Za-z0-9_-]+\.apps\.googleusercontent\.com', client_id)
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,256}', client_secret)
            or installed['auth_uri'] not in {'https://accounts.google.com/o/oauth2/auth',
                                            'https://accounts.google.com/o/oauth2/v2/auth'}
            or installed['token_uri'] != 'https://oauth2.googleapis.com/token'):
        raise ValueError('Expected a Google Desktop OAuth file.')
    fields = ('client_id', 'client_secret', 'auth_uri', 'token_uri')
    return {'installed': {key: installed[key] for key in fields}}


def gmail_router(google):
    router = APIRouter(prefix='/gmail')
    lock = Lock()
    latest = None
    client_file = google.home / 'client_secret.json'

    def publish_url(attempt, url):
        target = urlsplit(url)
        if target.scheme != 'https' or target.netloc != AUTH_HOST[attempt.provider]:
            raise ValueError('Unexpected Gmail consent origin.')
        attempt.url.set_result(url)

    def finish(attempt, **connection):
        with lock:
            if latest is not attempt:
                return
            token = connection.pop('token', None)
            if token is not None:
                save_oauth_token(google.home, token)
            google.save_gmail(provider=attempt.provider, pending=None, **connection)
            attempt.status = 'connected'

    def sign_in(attempt):
        try:
            if attempt.provider == 'direct':
                connect(google.home.parent, announce=lambda url: publish_url(attempt, url), open_browser=False,
                        timeout=SIGN_IN_SECONDS, save_credentials=lambda token: finish(attempt, token=token))
                return
            url, account = ComposioGmail().link()
            publish_url(attempt, url)
            mailbox = ComposioGmail(account)
            deadline = monotonic() + SIGN_IN_SECONDS
            while monotonic() < deadline and not attempt.retired.wait(2):
                status = mailbox.link_status()
                if status == 'ACTIVE' and mailbox.email():
                    finish(attempt, account=account)
                    return
                if status not in PENDING_COMPOSIO:
                    break
        except Exception:
            # Provider errors can contain credentials, authorization URLs or mailbox addresses.
            pass
        finally:
            with lock:
                if attempt.status == 'waiting':
                    attempt.status = 'failed'
                if not attempt.url.done():
                    attempt.url.set_result('')
                attempt.completed.set()

    @router.post('/client')
    def import_client(file: UploadFile):
        try:
            raw = file.file.read(CLIENT_BYTES + 1)
            if len(raw) > CLIENT_BYTES:
                raise ValueError('Invalid size.')
            document = desktop_client(raw)
        except (KeyError, TypeError, ValueError):
            raise HTTPException(422, 'Choose the Desktop OAuth JSON file downloaded from Google.') from None
        with lock:
            if latest and latest.status == 'waiting' and latest.provider == 'direct':
                raise HTTPException(409, 'Finish the current Google sign-in before changing its setup file.')
            private_write(client_file, json.dumps(document))
        return {'configured': True}

    @router.post('/connect')
    def start(provider: GmailProvider = 'direct'):
        nonlocal latest
        if provider == 'direct' and not client_file.is_file() and not packaged_client():
            raise HTTPException(409, 'Add your Google Desktop OAuth setup file first.')
        if provider == 'composio' and not ComposioGmail().configured:
            raise HTTPException(409, 'Ask your workspace administrator to set up Composio first.')
        with lock:
            if latest is None or latest.provider != provider or latest.status != 'waiting':
                if latest is not None:
                    latest.retired.set()
                    latest.completed.set()
                latest = SignIn(provider)
                Thread(target=sign_in, args=(latest,), daemon=True).start()
            attempt = latest
        try:
            url = attempt.url.result(timeout=12)
        except TimeoutError:
            url = ''
        if not url:
            raise HTTPException(409, 'Could not open Gmail sign-in. Check your setup and try again.')
        return {'url': url, 'attempt': attempt.id}

    @router.get('/connection/{attempt_id}')
    def connection_status(attempt_id: str, wait: bool = False):
        with lock:
            attempt = latest
            if attempt is None or attempt.id != attempt_id:
                return {'status': 'failed'}
        if wait:
            attempt.completed.wait(15)
        with lock:
            return {'status': attempt.status if latest is attempt else 'failed'}

    @router.post('/check')
    def check(provider: GmailProvider = 'direct'):
        with lock:
            if latest and latest.status == 'waiting':
                raise HTTPException(409, 'Gmail sign-in is still in progress.')
            state = google.gmail_settings()
        try:
            if provider == 'composio':
                account = state.get('pending') or state.get('account')
                if not ComposioGmail(account).email():
                    raise ValueError('Gmail did not return a mailbox.')
            else:
                google.check_connection()
            with lock:
                if (latest and latest.status == 'waiting') or state != google.gmail_settings():
                    raise ValueError('Gmail changed while checking the mailbox.')
                google.save_gmail(provider=provider, pending=None, **({'account': account} if provider == 'composio' else {}))
        except Exception:
            raise HTTPException(409, 'Gmail could not be verified. Finish sign-in or reconnect.') from None
        return {'connected': True}

    return router

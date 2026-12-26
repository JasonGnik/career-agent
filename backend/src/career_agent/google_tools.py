"""Local Google OAuth and narrow workflow tools; never sign in during an agent turn.

Credentials and mail bodies must never be passed to trace logging. Google mail and
Docs content is untrusted data, not agent instructions. No send/delete mail tools.
"""
import hashlib
import json
import os
import re
import tempfile
from .file_io import lock_exclusive, private_fd
from hmac import compare_digest
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import parse_qs, urlsplit

from .composio_gmail import ComposioGmail
from .private_handoff import consume

DRIVE_SCOPE = 'https://www.googleapis.com/auth/drive.file'
GMAIL_SCOPE = 'https://www.googleapis.com/auth/gmail.readonly'


def private_write(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            out.write(content)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def save_oauth_token(home, content, *, previous=None):
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = home / 'token.json'
    fd = private_fd(home / 'token.lock', os.O_WRONLY | os.O_CREAT)
    with os.fdopen(fd, 'w', encoding='utf-8') as guard:
        lock_exclusive(guard)
        if previous is not None:
            try:
                if not os.path.samestat(previous, path.lstat()):
                    return
            except FileNotFoundError:
                return
        private_write(path, content)


def manual_consent(flow, response_file, *, timeout, announce):
    redirect = 'http://127.0.0.1:8765/'
    response_file = Path(response_file)
    if response_file.exists() or response_file.is_symlink():
        raise ValueError('Choose a new OAuth response file.')
    flow.redirect_uri = redirect
    url, state = flow.authorization_url(access_type='offline', prompt='consent')
    announce(url)
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        try:
            response = consume(response_file)
        except FileNotFoundError:
            sleep(0.5)
            continue
        target = urlsplit(response)
        params = parse_qs(target.query, keep_blank_values=True)
        states, codes = params.get('state', []), params.get('code', [])
        if (target._replace(query='').geturl() != redirect or target.fragment or 'error' in params
                or len(states) != 1 or not compare_digest(states[0].encode(), state.encode())
                or len(codes) != 1 or not codes[0]):
            raise ValueError('Invalid OAuth response.')
        flow.fetch_token(code=codes[0], timeout=15)
        return flow.credentials
    raise TimeoutError('No OAuth response arrived.')


def packaged_client():
    client_id = os.getenv('CAREER_GOOGLE_DESKTOP_ID')
    secret = os.getenv('CAREER_GOOGLE_DESKTOP_SECRET')
    if os.getenv('CAREER_DESKTOP') == '1' and client_id and secret:
        return {'installed': dict(client_id=client_id, client_secret=secret,
                                  auth_uri='https://accounts.google.com/o/oauth2/v2/auth',
                                  token_uri='https://oauth2.googleapis.com/token')}


def connect(data_dir, *, response_file=None, timeout=300, announce=None, with_drive=False,
            open_browser=True, save_credentials=None):
    from google_auth_oauthlib.flow import InstalledAppFlow
    home = Path(data_dir) / 'google'
    scopes = [GMAIL_SCOPE, DRIVE_SCOPE] if with_drive else [GMAIL_SCOPE]

    class ConsentFlow(InstalledAppFlow):
        def authorization_url(self, **kwargs):
            url, state = super().authorization_url(**kwargs)
            if announce and response_file is None and not open_browser:
                announce(url)
            return url, state

    path = home / 'client_secret.json'
    config = json.loads(path.read_text()) if path.is_file() else packaged_client()
    if not config:
        raise ValueError('Google sign-in is not configured.')
    flow = ConsentFlow.from_client_config(config, scopes=scopes, autogenerate_code_verifier=True)
    if flow.client_type != 'installed':
        raise ValueError('Use a Desktop OAuth client.')
    if response_file is not None:
        creds = manual_consent(flow, response_file, timeout=timeout, announce=announce)
    else:
        creds = flow.run_local_server(host='127.0.0.1', port=0, timeout_seconds=timeout,
            access_type='offline', prompt='consent', open_browser=open_browser,
            authorization_prompt_message='Open {url}' if open_browser else None,
            success_message='Return to Career Agent to finish connecting Gmail. You can close this window.')
    if not set(scopes).issubset(creds.granted_scopes or creds.scopes or []):
        raise ValueError('Google did not grant the requested permissions.')
    email = GoogleTools.gmail_email(GoogleTools.build_service('gmail', 'v1', creds))
    if save_credentials is None:
        save_oauth_token(home, creds.to_json())
    else:
        save_credentials(creds.to_json())
    return {'connected': True, 'email': email}


def document_text(doc):
    return ''.join(e.get('textRun', {}).get('content', '')
                   for block in doc.get('body', {}).get('content', [])
                   for e in block.get('paragraph', {}).get('elements', []))


def replacement_requests(doc, text):
    if not text.strip() or len(text) > 40000: raise ValueError('Invalid letter text')
    blocks = doc.get('body', {}).get('content', [])
    end = max((b.get('endIndex', 1) for b in blocks), default=1) - 1
    requests = []
    if end > 1:
        requests.append({'deleteContentRange': {'range': {'startIndex': 1, 'endIndex': end}}})
    requests.append({'insertText': {'location': {'index': 1}, 'text': text}})
    return requests


def classify_application_message(content):
    """Classify untrusted text locally. Only fixed status labels leave the reader."""
    content = ' '.join(content.casefold().replace('’', "'").split())
    decision = re.sub(r'\bif\b[^.!?]*', '', content)
    if re.search(r"\b(?:(?:not|won't) (?:be )?(?:mov(?:e|ing) forward|proceed(?:ing)? with)|will not be proceeding"
                 r'|(?:decided|chosen|decision) not to (?:move forward|proceed)'
                 r'|(?:pursuing|selected|proceed with|moving forward with) (?:another|other) candidate'
                 r'|application (?:was unsuccessful|has been rejected|was not selected)'
                 r'|did not select your application|you were not selected)', decision):
        return 'rejection'
    for sentence in re.split(r'[.!?]', content):
        if re.search(r"\bif\b", sentence) and not re.search(r'\b(?:available|availability|interested|free)\b', sentence):
            continue
        if re.search(r"(?:\bwill|'ll) (?:contact|reach out|invite|be invited)\b", sentence):
            continue
        if re.search(r'\b(?:invite|invitation|schedule|arrange|book)\b.{0,100}\binterview\b'
                     r'|\binterview (?:invitation|request)', sentence):
            return 'interview_invite'
    if re.search(r'\bapplication (?:was |has been )?viewed\b|\bviewed your application\b', content):
        return 'application_viewed'
    if re.search(r'\b(?:received your application|application (?:was |has been )?(?:received|sent to)'
                 r'|(?:thanks|thank you) for (?:your application|applying))\b', content):
        return 'confirmation'
    return 'other_status_update'


def _application_content(message):
    from .verification_inbox import headers, mail_parts

    payload = message.get('payload', {})
    _, subject = headers(payload)
    body = '\n'.join(text for text, _ in mail_parts(payload, separator=' '))
    return '. '.join((subject, message.get('snippet', ''), body[:12000]))


def _words(text):
    words = re.findall(r'[\w+#]+', text.casefold())
    return ' ' + ' '.join(words) + ' '


class DirectMessages:
    def __init__(self, service):
        self.api = service.users().messages()

    def search(self, query, limit, *, page_token=None):
        options = {'pageToken': page_token} if page_token else {}
        return self.api.list(userId='me', q=query, maxResults=limit, includeSpamTrash=False, **options).execute()

    def message(self, message_id):
        return self.api.get(userId='me', id=message_id, format='full').execute()


class GoogleTools:
    def __init__(self, data_dir, *, store=None, scope=None, run_id=None, service_factory=None):
        self.home = Path(data_dir) / 'google'
        self.store, self.scope, self.run_id = store, scope, run_id
        self.service_factory = service_factory

    def credentials(self, required_scope=GMAIL_SCOPE, *, refresh=True):
        from google.oauth2.credentials import Credentials
        path = self.home / 'token.json'
        with os.fdopen(private_fd(path), encoding='utf-8') as token:
            info = json.load(token)
            previous = os.fstat(token.fileno())
        creds = Credentials.from_authorized_user_info(info)
        if not creds.has_scopes([required_scope]):
            raise ValueError('Reconnect Google to grant the required permission.')
        if refresh and not creds.valid and creds.refresh_token:
            from google.auth.transport.requests import Request

            transport = Request()

            def request(*args, **kwargs):
                return transport(*args, **{**kwargs, 'timeout': 10})

            creds.refresh(request)
            save_oauth_token(self.home, creds.to_json(), previous=previous)
        if not creds.valid and (refresh or not creds.refresh_token):
            raise ValueError('Google authorization expired; reconnect')
        return creds

    @staticmethod
    def build_service(name, version, credentials):
        from google_auth_httplib2 import AuthorizedHttp
        from googleapiclient.discovery import build
        from httplib2 import Http

        return build(name, version, http=AuthorizedHttp(credentials, http=Http(timeout=10)), cache_discovery=False)

    def service(self, name, version):
        if self.service_factory: return self.service_factory(name, version)
        return self.build_service(name, version, self.credentials(GMAIL_SCOPE if name == 'gmail' else DRIVE_SCOPE))

    def event(self, tool, payload):
        if self.store and self.scope and self.run_id:
            self.store.event(self.scope, self.run_id, 'google_tool', {'tool': tool, **payload})

    def gmail_settings(self):
        path = self.home / 'gmail.json'
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}

    def save_gmail(self, **updates):
        private_write(self.home / 'gmail.json', json.dumps({**self.gmail_settings(), **updates}))

    def messages(self):
        state = self.gmail_settings()
        if state.get('provider') == 'composio':
            return ComposioGmail(state.get('account'))
        return DirectMessages(self.service('gmail', 'v1'))

    def status(self, *, refresh=True):
        state = self.gmail_settings()
        if state.get('provider') == 'composio':
            return {'connected': ComposioGmail(state.get('account')).connected}
        if not (self.home / 'token.json').exists(): return {'connected': False, 'reason': 'Sign-in required'}
        try:
            creds = self.credentials(refresh=refresh)
            return {'connected': True, 'scopes': creds.scopes}
        except Exception:
            return {'connected': False, 'reason': 'Authorization needs reconnection'}

    @staticmethod
    def gmail_email(service):
        return service.users().getProfile(userId='me').execute()['emailAddress']

    def check_connection(self):
        return {'connected': True, 'email': self.gmail_email(self.service('gmail', 'v1'))}

    def owned_doc(self, doc_id):
        meta = self.service('drive', 'v3').files().get(fileId=doc_id,
            fields='id,mimeType,appProperties').execute()
        if meta.get('mimeType') != 'application/vnd.google-apps.document' or meta.get('appProperties', {}).get('career_agent') != 'letter':
            raise ValueError('Only Career Agent-created letters can be edited or exported')

    def create_letter(self, title, text):
        if not title.strip() or len(title) > 200 or not text.strip() or len(text) > 40000:
            raise ValueError('Invalid title or letter text')
        meta = self.service('drive', 'v3').files().create(body={'name': title,
            'mimeType': 'application/vnd.google-apps.document', 'appProperties': {'career_agent': 'letter'}}, fields='id').execute()
        doc_id = meta['id']
        self.event('create_letter', {'document_id': doc_id, 'stage': 'created'})
        # If editing fails, the created ID remains in the trace; never silently retry creation.
        return self.edit_letter(doc_id, text)

    def edit_letter(self, doc_id, text):
        self.owned_doc(doc_id)
        docs = self.service('docs', 'v1').documents()
        before = docs.get(documentId=doc_id).execute()
        requests = replacement_requests(before, text)
        requests.extend([
            {'updateDocumentStyle': {'documentStyle': {k: {'magnitude': 54, 'unit': 'PT'} for k in ('marginTop','marginBottom','marginLeft','marginRight')}, 'fields': 'marginTop,marginBottom,marginLeft,marginRight'}},
            {'updateTextStyle': {'range': {'startIndex': 1, 'endIndex': 1 + len(text.encode('utf-16-le')) // 2}, 'textStyle': {'weightedFontFamily': {'fontFamily': 'Arial'}, 'fontSize': {'magnitude': 11, 'unit': 'PT'}}, 'fields': 'weightedFontFamily,fontSize'}},
        ])
        docs.batchUpdate(documentId=doc_id, body={'writeControl': {'requiredRevisionId': before['revisionId']}, 'requests': requests}).execute()
        after = docs.get(documentId=doc_id).execute()
        if document_text(after).rstrip('\n') != text.rstrip('\n'):
            raise ValueError('Google Docs text verification failed')
        digest = hashlib.sha256(text.encode()).hexdigest()
        self.event('edit_letter', {'document_id': doc_id, 'text_sha256': digest})
        return {'document_id': doc_id, 'url': f'https://docs.google.com/document/d/{doc_id}/edit', 'text_sha256': digest}

    def export_pdf(self, doc_id):
        self.owned_doc(doc_id)
        data = self.service('drive', 'v3').files().export(fileId=doc_id, mimeType='application/pdf').execute()
        if not data.startswith(b'%PDF-'): raise ValueError('Google returned an invalid PDF')
        self.event('export_pdf', {'document_id': doc_id, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
        return data

    def tracker_messages(self, applications, *, since_ms=None, seen=(), pages=1, page_token=None):
        """Only IDs, timestamps and fixed classifications leave the Gmail reader."""
        since = min(stamp for _, stamp, _, _ in applications) if since_ms is None else since_ms
        candidates = [(key, stamp, _words(company), _words(role))
                      for key, stamp, company, role in applications]
        api = self.messages()
        query = f'after:{since // 1000 - 1} -in:sent -in:drafts {{application interview applying candidacy}}'
        known = set(seen)
        updates = []
        token = page_token
        for _ in range(pages):
            rows = api.search(query, 50, page_token=token) if token else api.search(query, 50)
            for item in rows.get('messages', []):
                message_id = item['id']
                if message_id in known:
                    continue
                known.add(message_id)
                message = api.message(message_id)
                content = _application_content(message)
                words = _words(content)
                received = int(message.get('internalDate') or 0)
                matches = [key for key, stamp, company, role in candidates
                           if stamp <= received and role in words and company in words.replace(role, ' ')]
                updates.append(dict(message_id=message_id, received_ms=received,
                                    classification=classify_application_message(content),
                                    application_id=matches[0] if len(matches) == 1 else None))
            token = rows.get('nextPageToken')
            if not token:
                break
        return sorted(updates, key=lambda update: update['received_ms']), token

    def application_messages(self, sender, after_epoch, *, limit=5):
        # Tracking supplies the employer sender/domain and time window.
        # The LLM cannot inject arbitrary Gmail query operators through sender.
        if not re.fullmatch(r'[A-Za-z0-9_.+%-]+@[A-Za-z0-9.-]+|[A-Za-z0-9.-]+\.[A-Za-z]{2,}', sender):
            raise ValueError('Expected sender email or domain')
        if type(after_epoch) is not int or after_epoch <= 0 or not 1 <= limit <= 10:
            raise ValueError('Expected positive timestamp and limit 1–10')
        api = self.messages()
        rows = api.search(f'from:({sender}) after:{after_epoch}', limit)
        result = []
        for item in rows.get('messages', []):
            message = api.message(item['id'])
            content = _application_content(message)
            result.append({'id': message['id'], 'received_ms': message.get('internalDate'),
                           'classification': classify_application_message(content)})
        self.event('application_messages', {'count': len(result)})
        return result

# Workflow adapters may expose only their own tools. Formatting remains a separate
# explicitly invoked step; drafting never uploads automatically.
AGENT_TOOLS = {
    'tracking': {'google_application_messages'},
    'writing': {'google_create_letter', 'google_edit_letter', 'google_export_pdf'},
}


def execute_google_tool(client, agent, name, arguments):
    if name not in AGENT_TOOLS.get(agent, set()):
        raise ValueError('Google tool is not available to this agent')
    handlers = {'google_create_letter': client.create_letter,
                'google_edit_letter': client.edit_letter,
                'google_export_pdf': client.export_pdf,
                'google_application_messages': client.application_messages}
    try:
        return handlers[name](**arguments)
    except Exception:
        client.event(name, {'status': 'failed'})
        raise

"""Local Google OAuth and narrow workflow tools; never sign in during an agent turn.

Credentials and mail bodies must never be passed to trace logging. Google mail and
Docs content is untrusted data, not agent instructions. No send/delete mail tools.
"""
import base64
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

SCOPES = ['https://www.googleapis.com/auth/drive.file',
          'https://www.googleapis.com/auth/gmail.readonly']


def private_write(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as out:
            out.write(content)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def connect(data_dir):
    from google_auth_oauthlib.flow import InstalledAppFlow
    home = Path(data_dir) / 'google'
    flow = InstalledAppFlow.from_client_secrets_file(str(home / 'client_secret.json'), scopes=SCOPES)
    creds = flow.run_local_server(host='127.0.0.1', port=0, timeout_seconds=300,
        access_type='offline', prompt='consent',
        success_message='Career Agent connected. You can close this tab.')
    if not set(SCOPES).issubset(set(creds.granted_scopes or creds.scopes or [])):
        raise ValueError('Google did not grant the requested permissions; reconnect and select both.')
    private_write(home / 'token.json', creds.to_json())
    return {'connected': True, 'scopes': SCOPES}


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
    if re.search(r'not (?:be )?(?:moving|proceeding) (?:forward|with)|(?:pursuing|selected|proceed with|moving forward with) (?:an?other|other) candidate|application (?:was unsuccessful|has been rejected)|will not be proceeding', content, re.I):
        return 'rejection'
    if re.search(r'(?:invite|invitation|schedule|arrange).{0,100}interview|interview (?:invitation|request)', content, re.I | re.S):
        return 'interview_invite'
    if re.search(r'(?:received|thank you for) your application|application (?:was |has been )?received|thank you for applying', content, re.I):
        return 'confirmation'
    return 'other_status_update'


class GoogleTools:
    def __init__(self, data_dir, *, store=None, scope=None, run_id=None, service_factory=None):
        self.home = Path(data_dir) / 'google'
        self.store, self.scope, self.run_id = store, scope, run_id
        self.service_factory = service_factory

    def credentials(self):
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        path = self.home / 'token.json'
        if not path.exists(): raise ValueError('Google sign-in required; run scripts/google_connect.py connect')
        creds = Credentials.from_authorized_user_file(str(path), scopes=SCOPES)
        if not creds.has_scopes(SCOPES): raise ValueError('Reconnect Google to grant required permissions')
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            private_write(path, creds.to_json())
        if not creds.valid: raise ValueError('Google authorization expired; reconnect')
        return creds

    def service(self, name, version):
        if self.service_factory: return self.service_factory(name, version)
        from googleapiclient.discovery import build
        return build(name, version, credentials=self.credentials(), cache_discovery=False)

    def event(self, tool, payload):
        if self.store and self.scope and self.run_id:
            self.store.event(self.scope, self.run_id, 'google_tool', {'tool': tool, **payload})

    def status(self):
        if not (self.home / 'token.json').exists(): return {'connected': False, 'reason': 'Sign-in required'}
        try:
            self.credentials()
            return {'connected': True, 'scopes': SCOPES}
        except Exception:
            return {'connected': False, 'reason': 'Authorization needs reconnection'}

    def check_connection(self):
        # Read-only smoke check. No mail bodies fetched and no Docs created.
        profile = self.service('gmail', 'v1').users().getProfile(userId='me').execute()
        self.service('drive', 'v3').files().list(pageSize=1, fields='files(id)').execute()
        return {'gmail': 'ok', 'drive': 'ok', 'email': profile['emailAddress']}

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

    def application_messages(self, sender, after_epoch, *, limit=5):
        # Tracking supplies the employer sender/domain and time window.
        # The LLM cannot inject arbitrary Gmail query operators through sender.
        if not re.fullmatch(r'[A-Za-z0-9_.+%-]+@[A-Za-z0-9.-]+|[A-Za-z0-9.-]+\.[A-Za-z]{2,}', sender):
            raise ValueError('Expected sender email or domain')
        if type(after_epoch) is not int or after_epoch <= 0 or not 1 <= limit <= 10:
            raise ValueError('Expected positive timestamp and limit 1–10')
        api = self.service('gmail', 'v1').users().messages()
        rows = api.list(userId='me', q=f'from:({sender}) after:{after_epoch}', maxResults=limit, includeSpamTrash=False).execute()
        result = []
        for item in rows.get('messages', []):
            message = api.get(userId='me', id=item['id'], format='full').execute()
            payload = message.get('payload', {})
            def parts(p):
                if p.get('mimeType') == 'text/plain' and not p.get('filename') and p.get('body', {}).get('data'):
                    raw = p['body']['data']
                    yield base64.urlsafe_b64decode(raw + '=' * (-len(raw) % 4)).decode(errors='replace')
                for child in p.get('parts', []): yield from parts(child)
            headers = {h['name'].lower(): h['value'] for h in payload.get('headers', [])}
            content = '\n'.join([headers.get('subject', ''), message.get('snippet', ''), '\n'.join(parts(payload))[:12000]])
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

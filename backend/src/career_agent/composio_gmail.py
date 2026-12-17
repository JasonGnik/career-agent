"""Composio Connect Link and the three Gmail reads used by Career Agent."""
import os
from urllib.parse import quote, urlsplit

import httpx

API = 'https://backend.composio.dev/api/v3.1'
MAILBOX = 'https://gmail.googleapis.com/gmail/v1/users/me'


class ComposioGmail:
    def __init__(self, account=None):
        self.key = os.getenv('COMPOSIO_API_KEY', '').strip()
        self.config = os.getenv('COMPOSIO_GMAIL_AUTH_CONFIG_ID', '').strip()
        self.user = os.getenv('COMPOSIO_USER_ID', '').strip()
        self.configured = bool(self.key and self.config and self.user)
        self.account = account or {}

    @property
    def connected(self):
        return (self.configured and self.account.get('config') == self.config
                and self.account.get('user') == self.user and bool(self.account.get('id')))

    def _post(self, path, body):
        if not self.configured:
            raise ValueError('Configure Composio on the backend.')
        response = httpx.post(API + path, json=body, headers={'x-api-key': self.key}, timeout=10)
        response.raise_for_status()
        return response.json()

    def link(self):
        result = self._post('/connected_accounts/link', dict(auth_config_id=self.config, user_id=self.user))
        url = urlsplit(result['redirect_url'])
        account_id = result['connected_account_id']
        if (url.scheme != 'https' or url.netloc != 'connect.composio.dev'
                or not isinstance(account_id, str) or not account_id):
            raise ValueError('Invalid Composio Connect Link.')
        return result['redirect_url'], dict(id=account_id, user=self.user, config=self.config)

    def link_status(self):
        if not self.connected:
            raise ValueError('Gmail connection changed.')
        path = '/connected_accounts/' + quote(self.account['id'], safe='')
        response = httpx.get(API + path, headers={'x-api-key': self.key}, timeout=10)
        response.raise_for_status()
        return response.json()['status']

    def _read(self, path, **query):
        if not self.connected:
            raise ValueError('Reconnect Gmail through Composio.')
        result = self._post('/tools/execute/proxy', dict(
            method='GET', endpoint=MAILBOX + path, connected_account_id=self.account['id'], user_id=self.user,
            parameters=[dict(name=k, value=str(v), type='query') for k, v in query.items()]))
        if result.get('status') != 200 or not isinstance(result.get('data'), dict):
            raise ValueError('Gmail lookup failed.')
        return result['data']

    def email(self):
        return self._read('/profile')['emailAddress']

    def search(self, query, limit, *, page_token=None):
        options = {'pageToken': page_token} if page_token else {}
        return self._read('/messages', q=query, maxResults=limit, includeSpamTrash='false', **options)

    def message(self, message_id):
        return self._read('/messages/' + quote(message_id, safe=''), format='full')

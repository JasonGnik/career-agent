"""Read-only credential checks. Never return provider output or exceptions."""
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

import httpx

from .codex_provider import claude_signed_in, codex_env, signed_in
from .models import StrictModel


class Connection(StrictModel):
    ok: bool
    code: str
    message: str


def check_connection(config, *, console_root=None):
    if config['CAREER_MODEL_PROVIDER'] == 'claude':
        executable = shutil.which('claude')
        if not executable:
            return Connection(ok=False, code='missing_cli', message='Install Claude Code CLI.')
        try:
            with TemporaryDirectory(prefix='career-login-') as cwd:
                if claude_signed_in(executable, cwd=cwd, env=codex_env(), text=True):
                    return Connection(ok=True, code='ok', message='Claude Code CLI is signed in.')
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
            return Connection(ok=False, code='cli_error', message='Check claude auth status in a terminal.')
        return Connection(ok=False, code='unauthenticated_cli', message='Sign in with claude auth login.')
    if config['CAREER_MODEL_PROVIDER'] == 'codex':
        executable = shutil.which('codex')
        if not executable:
            return Connection(ok=False, code='missing_cli', message='Install Codex CLI on the machine running Career Agent.')
        try:
            with TemporaryDirectory(prefix='career-login-') as cwd:
                if signed_in(str(Path(executable).absolute()), cwd=cwd, env=codex_env(), text=True):
                    return Connection(ok=True, code='ok', message='Codex CLI is signed in with ChatGPT.')
        except (OSError, subprocess.TimeoutExpired, UnicodeError):
            return Connection(ok=False, code='cli_error', message='Could not run Codex. Check codex login status in a terminal.')
        return Connection(ok=False, code='unauthenticated_cli',
                          message='Run codex login --device-auth and sign in with ChatGPT, then test again.')

    profile = None
    if config['CAREER_MODEL_PROVIDER'] == 'openai':
        name = 'OpenAI'
        key = config['OPENAI_API_KEY'].strip()
        url = 'https://api.openai.com/v1/models/' + quote(config['CAREER_OPENAI_MODEL'], safe='')
        headers = {'Authorization': 'Bearer ' + key}
    elif config['CAREER_MODEL_PROVIDER'] == 'gemini':
        from .gemini_provider import model_url

        name = 'Gemini'
        key = config['GEMINI_API_KEY'].strip()
        url = model_url(config['CAREER_GEMINI_MODEL'])
        headers = {'x-goog-api-key': key}
    elif config['CAREER_MODEL_PROVIDER'] == 'anthropic':
        name = 'Anthropic'
        url = 'https://api.anthropic.com/v1/models/' + quote(config['CAREER_OPPORTUNITY_MODEL'], safe='')
        headers = {'anthropic-version': '2023-06-01'}
        profile = config.get('CAREER_ANTHROPIC_CONSOLE_PROFILE')
        if profile:
            from .anthropic_console import OAUTH_BETA, access_token

            try:
                if console_root is None:
                    raise ValueError('Local workspace required')
                key = access_token(console_root, profile)
            except ValueError:
                return Connection(ok=False, code='reauth', message='Reconnect your Claude Console account.')
            headers.update({'Authorization': 'Bearer ' + key, 'anthropic-beta': OAUTH_BETA})
        else:
            key = config['ANTHROPIC_API_KEY'].strip()
            headers['x-api-key'] = key
    else:
        return Connection(ok=False, code='unsupported', message='Choose a supported provider.')
    if not key:
        return Connection(ok=False, code='missing_key', message=f'Enter your {name} API key.')
    try:
        result = httpx.get(url, timeout=8, headers=headers)
    except (httpx.HTTPError, UnicodeError):
        return Connection(ok=False, code='network', message=f'Cannot reach {name}. Check your network and try again.')
    if result.status_code == 200:
        return Connection(ok=True, code='ok', message=f'{name} accepted this key for the selected model.')
    if result.status_code == 401 and profile:
        return Connection(ok=False, code='reauth', message='Reconnect your Claude Console account.')
    if result.status_code == 401 or name == 'Gemini' and result.status_code == 400:
        return Connection(ok=False, code='invalid_key', message=f'Invalid or expired {name} key ({result.status_code}). Enter a new key.')
    if result.status_code == 429:
        return Connection(ok=False, code='rate_limit', message=f'{name} rate limit reached (429). Wait and try again.')
    if result.status_code in (403, 404):
        return Connection(ok=False, code='model_access', message=f'Check that your {name} workspace has access to this model.')
    return Connection(ok=False, code='provider_error', message=f'{name} returned HTTP {result.status_code}. Try again later.')

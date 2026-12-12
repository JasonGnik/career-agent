"""Read-only credential checks. Never return provider output or exceptions."""
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

import httpx

from .codex_provider import codex_env, signed_in
from .models import StrictModel


class Connection(StrictModel):
    ok: bool
    code: str
    message: str


def check_connection(config):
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

    if config['CAREER_MODEL_PROVIDER'] != 'anthropic':
        return Connection(ok=False, code='unsupported', message='Choose Anthropic or Codex CLI.')
    key = config['ANTHROPIC_API_KEY'].strip()
    if not key:
        return Connection(ok=False, code='missing_key', message='Enter your Anthropic API key.')
    model = quote(config['CAREER_OPPORTUNITY_MODEL'], safe='')
    try:
        result = httpx.get(f'https://api.anthropic.com/v1/models/{model}', timeout=8,
                           headers={'x-api-key': key, 'anthropic-version': '2023-06-01'})
    except (httpx.HTTPError, UnicodeError):
        return Connection(ok=False, code='network', message='Cannot reach Anthropic. Check your network and try again.')
    if result.status_code == 200:
        return Connection(ok=True, code='ok', message='Anthropic accepted this key for the selected model.')
    if result.status_code == 401:
        return Connection(ok=False, code='invalid_key', message='Invalid or expired Anthropic key (401). Enter a new key.')
    if result.status_code == 429:
        return Connection(ok=False, code='rate_limit', message='Anthropic rate limit reached (429). Wait and try again.')
    if result.status_code in (403, 404):
        return Connection(ok=False, code='model_access', message='Check that your Anthropic workspace has access to this model.')
    return Connection(ok=False, code='provider_error', message=f'Anthropic returned HTTP {result.status_code}. Try again later.')

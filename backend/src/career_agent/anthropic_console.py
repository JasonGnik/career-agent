"""Local Claude Console OAuth uses the official ant CLI’s isolated profile."""
import os
import re
import shutil
import subprocess
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from urllib.parse import urlsplit

from .codex_provider import codex_env

ORIGIN = 'https://api.anthropic.com'
OAUTH_BETA = 'oauth-2025-04-20'
PROFILE = 'career-agent'


def isolated_env(root, profile_id):
    if not re.fullmatch(r'[0-9a-f]{32}', profile_id):
        raise ValueError('Unknown Claude Console connection.')
    config_dir = root.resolve() / 'anthropic-console' / profile_id
    return config_dir, {**codex_env(), 'ANTHROPIC_CONFIG_DIR': str(config_dir)}


def authorize(root, attempt):
    executable = shutil.which('ant')
    if not executable:
        return False
    config_dir, env = isolated_env(root, attempt.id)
    config_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    cmd = [str(Path(executable).absolute()), 'auth', 'login', '--profile', PROFILE, '--no-browser', '--callback-port=0',
           '--console-url', 'https://platform.claude.com', '--base-url', ORIGIN,
           '--scope', 'user:profile user:inference']
    with subprocess.Popen(cmd, cwd=config_dir, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace') as process:
        consent = Queue(maxsize=1)

        def read_consent():
            published = False
            for line in process.stderr:
                if published:
                    continue
                value = line.strip()
                if not value.startswith('https://platform.claude.com/oauth/authorize?'):
                    continue
                url = urlsplit(value)
                if url.netloc == 'platform.claude.com' and url.path == '/oauth/authorize':
                    consent.put_nowait(value)
                    published = True
            if not published:
                consent.put_nowait(None)

        Thread(target=read_consent, daemon=True).start()
        try:
            url = consent.get(timeout=8)
            if not url:
                return False
            attempt.started.set_result(url)
            return process.wait(timeout=305) == 0
        except (Empty, subprocess.TimeoutExpired):
            return False
        finally:
            if process.poll() is None:
                process.kill()


def access_token(root, profile_id):
    from .file_io import lock_exclusive

    executable = shutil.which('ant')
    if not executable:
        raise ValueError('Install the Anthropic CLI to use Claude Console sign-in.')
    config_dir, env = isolated_env(root, profile_id)
    cmd = [str(Path(executable).absolute()), 'auth', 'print-credentials', '--profile', PROFILE, '--access-token']
    try:
        with (config_dir / 'refresh.lock').open('a', encoding='utf-8') as lock:
            lock_exclusive(lock)
            result = subprocess.run(cmd, cwd=config_dir, env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12, text=True)
        token = result.stdout.strip()
        if result.returncode == 0 and re.fullmatch(r'[!-~]{1,8192}', token):
            return token
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    raise ValueError('Reconnect Claude Console to use this workspace.')

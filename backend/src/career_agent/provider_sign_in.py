"""Track a local CLI’s browser handoff without sharing its credentials."""
import json
import shutil
import subprocess
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from queue import Empty, Full, Queue
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

from .codex_provider import codex_env


@dataclass
class Attempt:
    id: str = field(default_factory=lambda: uuid4().hex)
    started: Future = field(default_factory=Future)
    status: str = 'pending'


class BrowserSignIn:
    def __init__(self, authorize):
        self.authorize = authorize
        self.lock = Lock()
        self.attempt = None

    def begin(self):
        with self.lock:
            if self.attempt is None or self.attempt.status != 'pending':
                self.attempt = Attempt()
                Thread(target=self.run, args=(self.attempt,), daemon=True).start()
            attempt = self.attempt
        try:
            url = attempt.started.result(timeout=8)
        except TimeoutError:
            return None
        return {'id': attempt.id, 'url': url} if url else None

    def status(self, attempt_id):
        with self.lock:
            if self.attempt and self.attempt.id == attempt_id:
                return self.attempt.status
        return 'failed'

    def run(self, attempt):
        signed_in = False
        try:
            signed_in = self.authorize(attempt)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        finally:
            with self.lock:
                attempt.status = 'signed_in' if signed_in else 'failed'
                if not attempt.started.done():
                    attempt.started.set_result(None)


def codex_browser_login(attempt):
    executable = shutil.which('codex')
    if not executable:
        return False
    with TemporaryDirectory(prefix='career-codex-login-') as cwd, subprocess.Popen(
        [str(Path(executable).absolute()), 'app-server', '--listen', 'stdio://'], cwd=cwd, env=codex_env(),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, encoding='utf-8', errors='replace',
    ) as process:
        lines = Queue(maxsize=32)

        def read():
            try:
                for line in process.stdout:
                    lines.put_nowait(line)
                lines.put_nowait('')
            except (Full, OSError, ValueError):
                pass

        def send(**message):
            process.stdin.write(json.dumps(message) + '\n')
            process.stdin.flush()

        Thread(target=read, daemon=True).start()
        try:
            send(id=0, method='initialize', params={'clientInfo': {
                'name': 'career_agent', 'title': 'Career Agent', 'version': '0.1.0',
            }})
            login_id = None
            deadline = monotonic() + 8
            while (remaining := deadline - monotonic()) > 0:
                line = lines.get(timeout=remaining)
                if not line:
                    return False
                reply = json.loads(line)
                if not isinstance(reply, dict):
                    return False
                if reply.get('id') == 0:
                    if 'result' not in reply:
                        return False
                    send(method='initialized')
                    send(id=1, method='account/login/start', params={'type': 'chatgpt'})
                elif reply.get('id') == 1:
                    result = reply['result']
                    candidate = urlsplit(result['authUrl'])
                    login_id = result['loginId']
                    if (result['type'] != 'chatgpt' or not login_id or candidate.scheme != 'https'
                            or candidate.netloc not in ('auth.openai.com', 'chatgpt.com')):
                        return False
                    attempt.started.set_result(result['authUrl'])
                    deadline = monotonic() + 300
                elif login_id and reply.get('method') == 'account/login/completed':
                    params = reply['params']
                    if params['loginId'] == login_id:
                        return params['success'] is True
            return False
        except Empty:
            return False
        finally:
            if process.poll() is None:
                process.kill()

"""Adapt subscription CLI responses to the existing model message boundary."""
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .config import CLI_SETUP, readiness, settings
from .providers import BudgetStop, InvalidProviderJSON, ModelReply, ProviderLimit, ProviderTimeout, forces_tool
from .store import ident


class SubscriptionLimit(ProviderLimit):
    """The CLI reported a limit. Keep raw diagnostics out of the run trace."""


def retry_delay(message):
    relative = re.search(r'(?:retry[-_ ]after(?:_seconds)?|try again in|resets? in)[" :=]*'
                         r'(\d+(?:\.\d+)?)\s*(ms|h|m|s)?', message, re.I)
    if relative:
        return float(relative[1]) * {'h': 3600, 'm': 60, 'ms': .001}.get((relative[2] or '').lower(), 1)
    epoch = re.search(r'resets?[_ ]?at[" :=]+(\d{10})\b', message, re.I)
    if epoch:
        return max(1, int(epoch[1]) - time.time())
    # Codex prints local time and adds an ordinal date for later days.
    # Claude Code prints a clock followed by the user's IANA time zone.
    clock = re.search(r'(?:try again at|resets?(?: at)?) (?:(\w{3} \d{1,2})(?:st|nd|rd|th)?(?:, (\d{4})| at) )?'
                      r'(\d{1,2})(?::(\d{2}))?\s*(am|pm)(?: \(([^)]+)\))?', message, re.I)
    if clock:
        try:
            now = datetime.now(ZoneInfo(clock[6]) if clock[6] else None)
            date = now.date()
            if clock[1]:
                date = datetime.strptime(f'{clock[1]} {clock[2] or now.year}', '%b %d %Y').date()
                if not clock[2] and date < now.date():
                    date = date.replace(year=now.year + 1)
            hour = int(clock[3]) % 12 + (12 if clock[5].lower() == 'pm' else 0)
            reset = datetime(date.year, date.month, date.day, hour, int(clock[4] or 0), tzinfo=now.tzinfo)
            if not clock[1] and reset + timedelta(minutes=1) < now:
                reset += timedelta(days=1)
            return max(1, reset.timestamp() - now.timestamp())
        except (ValueError, ZoneInfoNotFoundError):
            pass
    if re.search(r'weekly|week[-_ ]?limit', message, re.I):
        return 7 * 86400
    if re.search(r'usage[-_ ]?(?:limit|exhausted)|session limit|hit your limit|out of credits|quota', message, re.I):
        return 5 * 3600
    return None


def cli_failure(message):
    if re.search(r'rate[-_ ]?limit|usage[-_ ]?(?:limit|exhausted)|(?:weekly|session) limit|hit your limit|'
                 r'out of credits|quota[-_ ]?(?:exhausted|exceeded)|too many requests|'
                 r'(?:^|\bhttp|\berror|\bmessage|\bstatus(?:_code)?)[" :=]*429\b', message, re.I | re.M):
        raise SubscriptionLimit(retry_delay(message))
    raise ValueError('CLI generation failed')


def codex_env():
    return {key: os.environ[key] for key in (
        'PATH', 'HOME', 'CODEX_HOME', 'LANG', 'LC_ALL', 'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS'
    ) if key in os.environ}


def signed_in(executable, **options):
    login = subprocess.run([executable, 'login', 'status'], capture_output=True, timeout=10, **options)
    return login.returncode == 0 and 'Logged in using ChatGPT' in (login.stdout + login.stderr)


def claude_signed_in(executable, **options):
    login = subprocess.run([executable, 'auth', 'status'], capture_output=True, timeout=10, **options)
    status = json.loads(login.stdout)
    return login.returncode == 0 and status['authMethod'] == 'claude.ai' and status['loggedIn'] is True


class SubscriptionProvider:
    name: str
    billing: str
    reasoning_effort = None

    def __init__(self, store, scope, run_id, *, model_key='CAREER_OPPORTUNITY_MODEL', model=None):
        self.store, self.scope, self.run_id = store, scope, run_id
        self.readiness_model = model_key
        state = readiness(settings(store.app_path.parent), model_key=model_key)
        if state['model_provider'] != self.name:
            raise ValueError(f'Expected CAREER_MODEL_PROVIDER={self.name}')
        if not state['ready']:
            raise ValueError('Live calls are disabled. ' + '; '.join(state['missing']))
        self.model = state['model']
        executable = shutil.which(self.name)
        if not executable:
            raise ValueError(CLI_SETUP[self.name][1])
        self.executable = str(Path(executable).absolute())
        self.env = codex_env()

    def respond(self, messages, tools, system, context):
        return self.generate(messages, tools, system)

    def check_configuration(self):
        try:
            self.store.check_daily_cap(self.scope)
        except ValueError as exc:
            raise BudgetStop(str(exc)) from None
        state = readiness(settings(self.store.app_path.parent), model_key=self.readiness_model)
        if state['model_provider'] != self.name:
            raise BudgetStop('Model provider changed during this run')
        if state['model'] != self.model:
            raise BudgetStop('Model changed during this run')
        if not state['ready']:
            raise BudgetStop('; '.join(state['missing']))

    def generate(self, messages, tools, system, *, search_uses=0, stage=None, output_limit=None):
        if search_uses or any(tool.get('type', 'custom') != 'custom' for tool in tools):
            raise ValueError('Server-side search tools require the Anthropic provider.')
        self.check_configuration()

        names = [tool['name'] for tool in tools]
        forced = bool(names) and forces_tool(stage)
        choices = names[:1] if forced else ['', *names]
        schema = {
            'type': 'object', 'additionalProperties': False, 'required': ['tool', 'content'],
            'properties': {'tool': {'type': 'string', 'enum': choices}, 'content': {'type': 'string'}},
        }
        # The envelope stays compatible with strict output schemas. Existing
        # harness validators check the selected tool's input after decoding.
        prompt = (
            'Produce one response for the application described below. Do not execute any tools. '
            'Application tool calls are proposals for the application to handle. '
            'For a tool call, set tool to its name and content to a JSON-encoded object matching its input_schema. '
            'For a text reply, set tool to the empty string and content to the reply text.\n'
            + json.dumps(dict(system=system, messages=messages, tools=tools, output_token_target=output_limit))
        )
        call_id = ident()
        meta = dict(call_id=call_id, parent_tool_call_id=getattr(self, 'parent_tool_call_id', None),
                    stage=stage or 'reasoning', model=self.model, provider=self.name, billing=self.billing)
        if self.reasoning_effort:
            meta['reasoning_effort'] = self.reasoning_effort
        started = time.monotonic()
        with TemporaryDirectory(prefix=f'career-{self.name}-') as workdir:
            options = dict(cwd=workdir, env=self.env, text=True)
            try:
                authenticated = self.login(self.executable, **options)
            except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
                authenticated = False
            if not authenticated:
                raise ValueError(CLI_SETUP[self.name][1])
            self.check_configuration()
            run = self.store.get_run(self.scope, self.run_id) or {}
            if run.get('cleared_at'):
                raise BudgetStop('Run cleared')
            if job_id := getattr(self, 'application_job_id', None):
                meta.update(application_job_id=job_id, application_stage=self.application_stage)
            elif run.get('finder_id'):
                meta['application_job_id'] = f"finder-{run['finder_id']}"
            elif job_id := run.get('application_id') or (run.get('job') or {}).get('id'):
                meta['application_job_id'] = job_id
            if not stage and run.get('stage'):
                meta['stage'] = run['stage']
            usage = dict(model=self.model) if self.name == 'codex' else {}
            self.store.event(self.scope, self.run_id, 'model_request', {**meta, 'tools': names})
            try:
                reply = self.invoke(prompt, schema, options, usage)
                tool, content = reply['tool'], reply['content']
                if tool not in choices or not isinstance(content, str):
                    raise ValueError()
                if tool:
                    args = json.loads(content)
                    if not isinstance(args, dict):
                        raise ValueError()
                    blocks = [dict(type='tool_use', id=ident(), name=tool, input=args)]
                else:
                    blocks = [dict(type='text', text=content)]
            except SubscriptionLimit as exc:
                self.store.event(self.scope, self.run_id, 'request_error',
                                 {**meta, 'error_type': 'SubscriptionLimit', 'retry_after': exc.retry_after})
                raise
            except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
                self.store.event(self.scope, self.run_id, 'request_error', {**meta, 'error_type': type(exc).__name__})
                if isinstance(exc, BudgetStop):
                    raise
                if isinstance(exc, json.JSONDecodeError):
                    raise InvalidProviderJSON('Model response contained invalid JSON.') from None
                if isinstance(exc, subprocess.TimeoutExpired):
                    raise ProviderTimeout('Model request timed out.') from None
                raise RuntimeError(f'{self.model} could not return a valid response. Check CLI setup and plan limits.') from None
            finally:
                tokens = {k: usage[k] for k in REPLY_TOKENS if k in usage}
                if usage:
                    meta['model'] = usage['model']
                    if 'reasoning_effort' in usage:
                        meta['reasoning_effort'] = usage['reasoning_effort']
                    self.store.event(self.scope, self.run_id, 'usage', {
                        **meta, **usage, 'latency_ms': round((time.monotonic() - started) * 1000),
                        'pricing_basis': f'{self.name} subscription' + ('' if tokens else ' (token usage unavailable)'),
                    })
        stop_reason = 'tool_use' if tool else 'end_turn'
        if (stage or '').startswith('finder_judge/'):
            from .finder.model import judge_response_trace
            response_trace = judge_response_trace(blocks)
        elif stage == 'interview':
            response_trace = {}
        else:
            response_trace = {'blocks': blocks}
        self.store.event(self.scope, self.run_id, 'model_response', {**meta, **response_trace, 'stop_reason': stop_reason})
        return ModelReply(blocks, stop_reason=stop_reason, call_id=call_id, **tokens)


REPLY_TOKENS = ('input_tokens', 'output_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens')


def codex_usage(stdout):
    usage = {}
    failed = False
    for line in (stdout or '').splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get('type') not in (
                'thread.started', 'turn.started', 'turn.completed', 'turn.failed'):
            continue
        failed = failed or event['type'] == 'turn.failed'
        counts = event.get('usage')
        if not isinstance(counts, dict):
            counts = {}
        model = event.get('model') or counts.get('model')
        if isinstance(model, str) and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}', model):
            usage['model'] = model
        effort = event.get('reasoning_effort') or counts.get('reasoning_effort')
        if effort in ('none', 'minimal', 'low', 'medium', 'high', 'xhigh'):
            usage['reasoning_effort'] = effort
        if event['type'] not in ('turn.completed', 'turn.failed'):
            continue
        for key in ('input_tokens', 'cached_input_tokens', 'output_tokens', 'reasoning_output_tokens'):
            value = counts.get(key)
            if type(value) is not int or value < 0:
                continue
            if key == 'cached_input_tokens' and value > usage.get('input_tokens', 0):
                continue
            usage[key] = usage.get(key, 0) + value
    return usage, failed


class CodexProvider(SubscriptionProvider):
    name = 'codex'
    billing = 'chatgpt_subscription'
    reasoning_effort = 'medium'

    login = staticmethod(signed_in)

    def invoke(self, prompt, schema, options, usage):
        workdir = options['cwd']
        schema_path = Path(workdir) / 'schema.json'
        output = Path(workdir) / 'reply.json'
        schema_path.write_text(json.dumps(schema), encoding='utf-8')
        command = [
            self.executable, 'exec', '--json', '--ignore-user-config', '--ignore-rules',
            '-m', self.model, '-c', f'model_reasoning_effort="{self.reasoning_effort}"',
            '--sandbox', 'read-only', '--ephemeral', '--skip-git-repo-check',
            '-c', 'approval_policy="never"', '-c', 'forced_login_method="chatgpt"',
            '-c', 'cli_auth_credentials_store="auto"',
            '-c', 'web_search="disabled"', '--disable', 'shell_tool', '--disable', 'shell_snapshot',
            '--disable', 'hooks', '--disable', 'plugins', '--disable', 'multi_agent_v2',
            '--output-schema', str(schema_path), '-o', str(output), '-',
        ]
        try:
            result = subprocess.run(command, input=prompt, capture_output=True, timeout=120, **options)
        except subprocess.TimeoutExpired as exc:
            usage.update(codex_usage(exc.stdout)[0])
            raise
        counts, failed = codex_usage(result.stdout)
        usage.update(counts)
        if failed or result.returncode or not output.exists():
            cli_failure((result.stderr or '') + '\n' + (result.stdout or ''))
        return json.loads(output.read_text(encoding='utf-8'))


class ClaudeProvider(SubscriptionProvider):
    name = 'claude'
    billing = 'claude_subscription'

    login = staticmethod(claude_signed_in)

    def invoke(self, prompt, schema, options, usage):
        result = subprocess.run([
            self.executable, '-p', '--tools', '', '--strict-mcp-config', '--disallowedTools', 'mcp__*',
            '--setting-sources', '',
            '--no-session-persistence', '--output-format', 'json', '--json-schema', json.dumps(schema),
        ], input=prompt, capture_output=True, timeout=120, **options)
        if result.returncode:
            cli_failure((result.stderr or '') + '\n' + (result.stdout or ''))
        response = json.loads(result.stdout)
        if response['is_error']:
            cli_failure(result.stdout)
        models = response.get('modelUsage')
        model = ', '.join(models) if isinstance(models, dict) and models else response.get('model')
        usage['model'] = model or 'Unknown'
        counts = response.get('usage')
        if isinstance(counts, dict):
            usage.update({k: counts[k] for k in REPLY_TOKENS if type(counts.get(k)) is int and counts[k] >= 0})
        return response['structured_output']

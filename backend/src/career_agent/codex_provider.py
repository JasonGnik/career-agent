"""Adapt subscription CLI responses to the existing model message boundary."""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from .config import CLI_SETUP, readiness
from .providers import BudgetStop, ModelReply, forces_tool
from .store import ident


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

    def __init__(self, store, scope, run_id, *, search_required=True, model_key='CAREER_OPPORTUNITY_MODEL', model=None):
        self.store, self.scope, self.run_id = store, scope, run_id
        self.search_required = search_required
        self.readiness_model = model_key
        state = readiness(require_search=search_required, model_key=model_key)
        if state['model_provider'] != self.name:
            raise ValueError(f'Expected CAREER_MODEL_PROVIDER={self.name}')
        if not state['ready']:
            raise ValueError('Live calls are disabled. ' + '; '.join(state['missing']))
        self.model, setup = CLI_SETUP[self.name]
        executable = shutil.which(self.name)
        if not executable:
            raise ValueError(setup)
        self.executable = str(Path(executable).absolute())
        self.env = codex_env()

    def respond(self, messages, tools, system, context):
        return self.generate(messages, tools, system)

    def check_configuration(self):
        state = readiness(require_search=self.search_required, model_key=self.readiness_model)
        if state['model_provider'] != self.name:
            raise BudgetStop('Model provider changed during this run')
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
        if job_id := getattr(self, 'application_job_id', None):
            meta.update(application_job_id=job_id, application_stage=self.application_stage)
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
            self.store.event(self.scope, self.run_id, 'model_request', {**meta, 'tools': names})
            try:
                reply = self.invoke(prompt, schema, options)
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
            except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
                self.store.event(self.scope, self.run_id, 'request_error', {**meta, 'error_type': type(exc).__name__})
                raise RuntimeError(f'{self.model} could not return a valid response. Check CLI setup and plan limits.') from None
        stop_reason = 'tool_use' if tool else 'end_turn'
        if (stage or '').startswith('finder_judge/'):
            from .finder.model import judge_response_trace
            response_trace = judge_response_trace(blocks)
        else:
            response_trace = {'blocks': blocks}
        self.store.event(self.scope, self.run_id, 'model_response', {**meta, **response_trace, 'stop_reason': stop_reason})
        self.store.event(self.scope, self.run_id, 'usage', {**meta, 'estimated_usd': 0,
                         'pricing_basis': f'{self.model} subscription (token usage unavailable)',
                         'latency_ms': round((time.monotonic() - started) * 1000)})
        return ModelReply(blocks, stop_reason=stop_reason, call_id=call_id)


class CodexProvider(SubscriptionProvider):
    name = 'codex'
    billing = 'chatgpt_subscription'

    login = staticmethod(signed_in)

    def invoke(self, prompt, schema, options):
        workdir = options['cwd']
        schema_path = Path(workdir) / 'schema.json'
        output = Path(workdir) / 'reply.json'
        schema_path.write_text(json.dumps(schema), encoding='utf-8')
        subprocess.run([
                self.executable, 'exec', '--ignore-user-config', '--ignore-rules',
                '--sandbox', 'read-only', '--ephemeral', '--skip-git-repo-check',
                '-c', 'approval_policy="never"', '-c', 'forced_login_method="chatgpt"',
                '-c', 'cli_auth_credentials_store="auto"',
                '-c', 'web_search="disabled"', '--disable', 'shell_tool', '--disable', 'shell_snapshot',
                '--disable', 'hooks', '--disable', 'plugins', '--disable', 'multi_agent_v2',
                '--output-schema', str(schema_path), '-o', str(output), '-',
            ], input=prompt, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                check=True, timeout=120, **options)
        return json.loads(output.read_text(encoding='utf-8'))


class ClaudeProvider(SubscriptionProvider):
    name = 'claude'
    billing = 'claude_subscription'

    login = staticmethod(claude_signed_in)

    def invoke(self, prompt, schema, options):
        result = subprocess.run([
            self.executable, '-p', '--tools', '', '--strict-mcp-config', '--disallowedTools', 'mcp__*',
            '--setting-sources', '',
            '--no-session-persistence', '--output-format', 'json', '--json-schema', json.dumps(schema),
        ], input=prompt, capture_output=True, check=True, timeout=120, **options)
        response = json.loads(result.stdout)
        if response['is_error']:
            raise ValueError()
        return response['structured_output']

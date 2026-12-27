"""Provider-neutral message boundary and paid provider USD accounting."""
import hashlib
import json
import math
import time
from .config import API_KEYS, HAIKU, MODEL_RATES, model_provider, settings, readiness
from dataclasses import dataclass
from .store import ident


class ProviderTimeout(RuntimeError):
    """A model request exceeded its time limit."""


class InvalidProviderJSON(RuntimeError):
    pass


class ProviderLimit(Exception):
    def __init__(self, retry_after=None):
        super().__init__('Provider usage limit reached')
        self.retry_after = retry_after


def rate_limit(exc):
    response = getattr(exc, 'response', None)
    if getattr(response, 'status_code', None) == 429:
        delay = response.headers.get('retry-after', '')
        return ProviderLimit(int(delay) if delay.isdecimal() else None)


class BudgetStop(ValueError):
    """A terminal budget decision, never a recoverable tool error."""


@dataclass
class ModelReply:
    blocks: list[dict]
    input_tokens: int = 0
    output_tokens: int = 0
    cost: float = 0
    stop_reason: str = "end_turn"
    call_id: str | None = None
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0


def token_rates(model, input_rate, output_rate, tokens):
    minimum_in, minimum_out = MODEL_RATES.get(model, (0., 0.))
    if model == HAIKU and tokens > 100000:
        minimum_in, minimum_out = .50, 2.50
    return max(input_rate, minimum_in), max(output_rate, minimum_out)


def create_provider(store, scope, run_id, **options):
    provider = AnthropicProvider
    selected = model_provider(settings(store.app_path.parent))
    if selected in ('codex', 'claude'):
        from .codex_provider import ClaudeProvider, CodexProvider
        provider = CodexProvider if selected == 'codex' else ClaudeProvider
    elif selected == 'openai':
        from .openai_provider import OpenAIProvider
        provider = OpenAIProvider
    elif selected == 'gemini':
        from .gemini_provider import GeminiProvider
        provider = GeminiProvider
    return provider(store, scope, run_id, **options)


def forces_tool(stage):
    return (stage or '').startswith('finder_judge/') or stage in (
        'card_extract', 'interview', 'finder_rewrite', 'rubric', 'resume_gate', 'profile_import', 'structured_writing',
        'writing_review', 'writing_revision', 'application_answer_judgment', 'application_navigation',
    )


class PaidProvider:
    name: str

    def __init__(self, store, scope, run_id, *, model_key="CAREER_OPPORTUNITY_MODEL", model=None):
        config = settings(store.app_path.parent)
        if config.get('CAREER_MODEL_PROVIDER') == 'muse-ember':
            raise NotImplementedError('Muse Ember is a reserved provider slot. No client or pricing is implemented.')
        if model_provider(config) != self.name:
            raise ValueError('Unknown model provider')
        self.readiness_model = model_key if config.get(model_key) else 'CAREER_OPPORTUNITY_MODEL'
        state = readiness(config, model_key=self.readiness_model)
        if not state["ready"]:
            raise ValueError("Live calls are disabled: " + "; ".join(state["missing"]))
        self.total_cap = float(config["CAREER_TOTAL_CAP_USD"])
        self.run_cap = state["run_cap"]
        self.input_rate = float(config["CAREER_INPUT_USD_PER_MTOK"])
        self.output_rate = float(config["CAREER_OUTPUT_USD_PER_MTOK"])
        self.api_key = config[API_KEYS[self.name][0]]
        self.store, self.scope, self.run_id = store, scope, run_id
        self.configure(config, model, model_key)

    def respond(self, messages, tools, system, context):
        return self.generate(messages, tools, system, output_limit=4000 if any(t.get("name") == "submit_jobs" for t in tools) else None)

    def check_configuration(self):
        try:
            self.store.check_daily_cap(self.scope)
        except ValueError as exc:
            raise BudgetStop(str(exc)) from None
        config = settings(self.store.app_path.parent)
        current = readiness(config, model_key=self.readiness_model)
        if current['model_provider'] != self.name:
            raise BudgetStop('Model provider changed during this run')
        if not current["ready"]:
            raise BudgetStop("Provider execution paused or configuration incomplete")
        if self.api_key != config[API_KEYS[self.name][0]]:
            raise BudgetStop(f"{API_KEYS[self.name][1]} key changed. Start a new run to use the new key.")
        self.run_cap = min(self.run_cap, current["run_cap"])
        self.total_cap = min(self.total_cap, current["total_cap"])
        self.input_rate = max(self.input_rate, float(config["CAREER_INPUT_USD_PER_MTOK"]))
        self.output_rate = max(self.output_rate, float(config["CAREER_OUTPUT_USD_PER_MTOK"]))
        return config

    def generate(self, messages, tools, system, *, search_uses=0, stage=None, output_limit=None):
        self.check_configuration()
        experiment = self.store.experiment_budget()
        if experiment:
            if experiment['status'] != 'active' or experiment['remaining_usd'] <= 0:
                raise BudgetStop('Shared experiment allowance paused or exhausted')
            # These token rates were verified against Anthropic pricing on 2026-11-09.
            # Unknown models and server-side tools need a fresh pricing review.
            if self.name != 'anthropic' or self.model not in ('claude-haiku-5-5','claude-sonnet-4-6'):
                raise BudgetStop('Experiment model pricing has not been verified')
            if search_uses or any(t.get('type', 'custom') != 'custom' for t in tools):
                raise BudgetStop('Server-side tools are disabled under the shared experiment allowance')
        finder_judge = (stage or '').startswith('finder_judge/')
        call_id = ident()
        meta = {"call_id": call_id, "provider": self.name, "parent_tool_call_id": getattr(self, 'parent_tool_call_id', None),
                "stage": stage or ("web_search" if search_uses else "reasoning"), "model": self.model,
                "tool": tools[0].get("name") if len(tools) == 1 else None}
        if job_id := getattr(self, 'application_job_id', None):
            meta['application_job_id'] = job_id
            meta['application_stage'] = self.application_stage
        args, cache_write = self.request(messages, tools, system, stage, search_uses, meta)
        # Finder's job records own the posting text. Keep it out of the event stream.
        trace_args = {k: v for k, v in args.items() if k not in ('messages', 'input', 'contents') or not finder_judge}
        if stage in ('interview', 'card_extract'):
            trace_args = {}
        self.store.event(self.scope, self.run_id, "model_request", {**meta, **trace_args})
        # Token counting estimates the complete request, including tool schemas.
        counting_started = time.monotonic()
        self.store.event(self.scope, self.run_id, "token_count_started", meta)
        try:
            count = self.count_tokens(args)
        except Exception as exc:
            self.store.event(self.scope, self.run_id, "request_error", {**meta, "phase": "token_count", "error_type": type(exc).__name__, "generation_sent": False})
            if limit_error := rate_limit(exc):
                raise limit_error from None
            raise RuntimeError("Provider request failed; see trace phase and error type") from None
        self.store.event(self.scope, self.run_id, "token_count", {**meta, "input_tokens": count, "latency_ms": round((time.monotonic() - counting_started) * 1000)})
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise BudgetStop('Invalid provider token estimate; no generation sent')
        max_output = output_limit if output_limit is not None else (4000 if search_uses else 1800)
        limit = 8000 if stage in ("interview", "rubric", "resume_gate", "structured_writing", "writing_review", "writing_revision") else 4000
        if stage == 'profile_import':
            limit = 32000
        if isinstance(max_output, bool) or not isinstance(max_output, int) or not 1 <= max_output <= limit:
            raise ValueError("Invalid output limit")
        self.check_configuration()
        # Reserve complete bounded output plus an input margin. Select the price
        # tier from the reservation bound, so near-threshold requests do not
        # accidentally reserve the cheaper tier then bill at the higher tier.
        input_bound = math.ceil(count * 1.20 + 1024 + (40000 if search_uses else 0))
        input_rate, output_rate = token_rates(self.model, self.input_rate, self.output_rate, input_bound)
        reserved = (input_bound * (1.25 if cache_write else 1) * input_rate + max_output * output_rate) / 1_000_000 + search_uses * .01
        try:
            charge = self.store.reserve(self.scope, self.run_id, reserved, self.total_cap, self.run_cap)
        except ValueError as exc:
            self.store.event(self.scope, self.run_id, "request_blocked", {**meta, "generation_sent": False, "reason": "Spending cap reached"})
            raise BudgetStop(str(exc)) from None
        started = time.monotonic()
        meta['charge_id'] = charge
        self.store.event(self.scope, self.run_id, "request_started", {**meta, "reserved_usd": reserved, "max_output_tokens": max_output,
            "input_usd_per_mtok": input_rate, "output_usd_per_mtok": output_rate,
            "reserved_input_tokens": input_bound})
        transient = ('APITimeoutError', 'APIConnectionError', 'InternalServerError', 'OverloadedError', 'RateLimitError')
        for attempt in (1, 2):
            try:
                blocks, stop_reason, usage, response_id, request_id = self.send(args, max_output)
                break
            except Exception as exc:
                limited = rate_limit(exc)
                if limited and (self.store.get_run(self.scope, self.run_id) or {}).get('result_type') in ('finder', 'answer_draft'):
                    self.store.settle(self.scope, charge, 0)
                    self.store.event(self.scope, self.run_id, 'request_error', {**meta, 'error_type': 'RateLimitError'})
                    raise limited from None
                retry = stage != 'card_extract' and attempt == 1 and (limited is not None or type(exc).__name__ in transient)
                self.store.event(self.scope, self.run_id, "request_error", {**meta, "phase": "generation", "error_type": type(exc).__name__,
                    "latency_ms": round((time.monotonic() - started) * 1000), "cost_status": "unknown; reservation retained",
                    "attempt": attempt, "will_retry": retry})
                if retry:
                    time.sleep(5)
                    self.check_configuration()
                    if token_rates(self.model, self.input_rate, self.output_rate, input_bound) != (input_rate, output_rate):
                        raise BudgetStop('Token prices changed. Start a new run.')
                    # The first charge is uncertain, so keep it reserved.
                    try:
                        charge = self.store.reserve(self.scope, self.run_id, reserved, self.total_cap, self.run_cap)
                    except ValueError:
                        retry = False
                if not retry:
                    self.store.pause_experiment_budget('Uncertain model charge; review provider billing before more live testing')
                    raise RuntimeError("Provider request failed; see trace phase and error type") from None
                started = time.monotonic()
                meta['charge_id'] = charge
                self.store.event(self.scope, self.run_id, "request_started", {**meta, "reserved_usd": reserved, "max_output_tokens": max_output,
                    "input_usd_per_mtok": input_rate, "output_usd_per_mtok": output_rate, "reserved_input_tokens": input_bound, "attempt": 2})
        if finder_judge:
            from .finder.model import judge_response_trace
            response_trace = judge_response_trace(blocks)
        elif stage in ('interview', 'card_extract'):
            response_trace = {}
        else:
            response_trace = {'blocks': blocks}
        self.store.event(self.scope, self.run_id, "model_response", {**meta, "response_id": response_id,
            "provider_request_id": request_id, "stop_reason": stop_reason, **response_trace})
        creation = getattr(usage, 'cache_creation_input_tokens', None)
        read = getattr(usage, 'cache_read_input_tokens', None)
        creation = 0 if creation is None else creation
        read = 0 if read is None else read
        server_usage = getattr(usage, "server_tool_use", None)
        used = (server_usage.get("web_search_requests", 0) if isinstance(server_usage, dict) else getattr(server_usage, "web_search_requests", 0)) or 0
        if any(isinstance(n, bool) or not isinstance(n, int) or n < 0 for n in (usage.input_tokens, usage.output_tokens, creation, read, used)):
            self.store.event(self.scope, self.run_id, 'request_error', {**meta, 'phase': 'accounting',
                             'reason': 'Invalid usage', 'cost_status': 'unknown; reservation retained'})
            self.store.pause_experiment_budget('Invalid usage accounting; reservation retained')
            raise BudgetStop('Invalid provider usage; reservation retained')
        input_rate, output_rate = token_rates(self.model, self.input_rate, self.output_rate, usage.input_tokens + creation + read)
        billed_input = usage.input_tokens + 1.25 * creation + .1 * read
        cost = (billed_input * input_rate + usage.output_tokens * output_rate) / 1_000_000 + used * .01
        self.store.settle(self.scope, charge, cost)
        self.store.event(self.scope, self.run_id, "usage", {**meta, "input_tokens": usage.input_tokens,
                         "output_tokens": usage.output_tokens, "estimated_usd": cost, "reserved_usd": reserved, "latency_ms": round((time.monotonic() - started) * 1000), "search_requests": used,
                         "cache_creation_input_tokens": creation, "cache_read_input_tokens": read,
                         "cache_savings_usd": (.9 * read - .25 * creation) * input_rate / 1_000_000,
                         "cache_creation_usd": creation * 1.25 * input_rate / 1_000_000,
                         "cache_read_usd": read * .1 * input_rate / 1_000_000,
                         "input_usd": billed_input * input_rate / 1_000_000, "output_usd": usage.output_tokens * output_rate / 1_000_000,
                         "search_usd": used * .01, "input_usd_per_mtok": input_rate, "output_usd_per_mtok": output_rate,
                         "pricing_basis": "Provider-reported usage × configured token rates; estimate, not invoice"})
        if cost > reserved:
            raise BudgetStop("Token estimate exceeded reservation; run stopped for budget review")
        return ModelReply(blocks, usage.input_tokens, usage.output_tokens, cost, stop_reason, call_id, creation, read)


class AnthropicProvider(PaidProvider):
    name = "anthropic"

    def configure(self, config, model, model_key):
        from anthropic import Anthropic
        self.cache_enabled = config.get('CAREER_PROMPT_CACHE') != '0'
        self.model = model or config.get(model_key) or config["CAREER_OPPORTUNITY_MODEL"]
        self.console_profile = config.get('CAREER_ANTHROPIC_CONSOLE_PROFILE', '')
        if self.console_profile:
            from .anthropic_console import OAUTH_BETA, ORIGIN, access_token
            from anthropic.lib.credentials import AccessToken

            def credentials():
                token = access_token(self.store.app_path.parent, self.console_profile)
                return AccessToken(token, expires_at=0)

            self.client = Anthropic(credentials=credentials, base_url=ORIGIN, max_retries=0, timeout=90,
                                    default_headers={'anthropic-beta': OAUTH_BETA})
        else:
            self.client = Anthropic(api_key=self.api_key, max_retries=0, timeout=90)

    def check_configuration(self):
        config = super().check_configuration()
        if self.console_profile != config.get('CAREER_ANTHROPIC_CONSOLE_PROFILE', ''):
            raise BudgetStop('Claude Console connection changed during this run')
        return config

    def count_tokens(self, args):
        return self.client.messages.count_tokens(**args).input_tokens

    def send(self, args, max_output):
        response = self.client.messages.create(**args, max_tokens=max_output)
        blocks = [b.model_dump(exclude_none=True) for b in response.content]
        return (blocks, getattr(response, 'stop_reason', 'end_turn'), response.usage,
                getattr(response, 'id', None), getattr(response, '_request_id', None))

    def request(self, messages, tools, system, stage, search_uses, meta):
        args = {"model": self.model, "system": system, "messages": messages, "tools": tools}
        if stage == "application_navigation":
            args["tool_choice"] = {"type": "auto", "disable_parallel_tool_use": True}
        if forces_tool(stage):
            if self.model == 'claude-haiku-5-5':
                args['thinking'] = {'type':'disabled'}
            args['tool_choice'] = {'type':'tool','name':tools[0]['name'],'disable_parallel_tool_use':True}
        cache_write = self.prepare_cache(args, meta)
        # Also reserve existing explicit SDK breakpoints from callers.
        blocks = list(tools)
        if isinstance(args['system'], list):
            blocks.extend(args['system'])
        for message in args['messages']:
            if isinstance(message.get('content'), list):
                blocks.extend(message['content'])
        for block in blocks:
            if isinstance(block, dict) and (control := block.get('cache_control')):
                if control.get('ttl', '5m') != '5m':
                    raise ValueError('Only five-minute prompt cache writes have configured pricing.')
                cache_write = True
        return args, cache_write

    def prepare_cache(self, args, meta):
        """Admit a 5-minute prefix only after observed reuse and an actual prefix token count."""
        messages, system = args['messages'], args['system']
        if (not self.cache_enabled or len(messages) != 1 or
                not isinstance(messages[0].get('content'), str) or not isinstance(system, str)):
            return False
        try:
            context = json.loads(messages[0]['content'])
        except ValueError:
            return False
        if not isinstance(context, dict):
            return False
        stable = ('profile_facts', 'facts', 'cited_facts', 'voice_samples', 'posting')
        blocks = [dict(type='text', text=json.dumps({k: context[k]}, ensure_ascii=False, separators=(',', ':')))
                  for k in stable if k in context]
        suffix = {k: v for k, v in context.items() if k not in stable}
        encode = lambda v: json.dumps(v, sort_keys=True, ensure_ascii=False).encode()
        prefix = hashlib.sha256(encode([self.scope, {k: v for k, v in args.items() if k != 'messages'}]))
        size = len(encode([args['tools'], system]))
        # Scope the reuse history to this store instance. Keep only digests, timestamps and token counts.
        history = getattr(self.store, '_cache_prefixes', {})
        now = time.monotonic()
        history = {k: entry for k, entry in history.items() if now - entry[0] < 300}
        self.store._cache_prefixes = history
        repeated = None
        for n in range(len(blocks) + 1):
            if n:
                data = encode(blocks[n - 1])
                prefix.update(data)
                size += len(data)
            key = prefix.hexdigest()
            if key in history and size >= 4096:
                repeated = n, key
            else:
                history[key] = (now, None)
        meta['stable_prefix_bytes'] = size
        if repeated is None:
            return False
        repeated, key = repeated
        head = blocks[:repeated]
        _, count = history[key]
        reused = count is not None
        if not reused:
            count_args = {**args, 'messages': [{'role': 'user', 'content': head or '.'}]}
            try:
                count = self.client.messages.count_tokens(**count_args).input_tokens
            except Exception:
                return False
            if type(count) is not int or count < 0:
                return False
            history[key] = (now, count)
        eligible = count >= 4096 + (0 if head else 8)
        self.store.event(self.scope, self.run_id, 'cache_prefix', {
            **meta, 'prefix_tokens': count, 'eligible': eligible, 'count_reused': reused})
        if not eligible:
            return False
        if head:
            blocks[repeated - 1]['cache_control'] = {'type': 'ephemeral'}
        else:
            args['system'] = [dict(type='text', text=system, cache_control={'type': 'ephemeral'})]
        if suffix:
            blocks.append(dict(type='text', text=json.dumps(suffix, ensure_ascii=False, separators=(',', ':'))))
        args['messages'] = [{'role': 'user', 'content': blocks or messages[0]['content']}]
        return True

"""Local provider setup and read-only Gmail sign-in."""
import math
import os
import shutil
from functools import partial
from threading import Lock
from typing import Annotated, Literal, get_args

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, SecretStr, StrictBool, ValidationError
from starlette.concurrency import run_in_threadpool

from .anthropic_console import authorize as console_authorize
from .provider_sign_in import BrowserSignIn, codex_browser_login
from .config import (API_KEYS, MODEL_RATES, PROVIDER_MODELS, environment_settings, provider_settings,
                     resolve_settings, save_provider as persist_provider, settings)
from .submission_mode import local_switch_available, save_local_switch, submit_enabled
from .provider_health import Connection, check_connection
from .composio_gmail import ComposioGmail
from .gmail_connection import GmailProvider, gmail_router
from .google_tools import GoogleTools, packaged_client
from .models import StrictModel
from . import credentials

Provider = Literal['anthropic', 'codex', 'openai', 'claude', 'gemini']
Amount = Annotated[float, Field(gt=0, allow_inf_nan=False, strict=True)]
FIELDS = {
    'answer_provider': 'CAREER_ANSWER_PROVIDER',
    'answer_effort': 'CAREER_ANSWER_EFFORT',
    'meta_model_api_key': 'META_MODEL_API_KEY',
    'model_provider': 'CAREER_MODEL_PROVIDER',
    'codex_model': 'CAREER_CODEX_MODEL',
    'anthropic_api_key': 'ANTHROPIC_API_KEY',
    'openai_api_key': 'OPENAI_API_KEY',
    'gemini_api_key': 'GEMINI_API_KEY',
    'run_cap_usd': 'CAREER_RUN_CAP_USD',
    'total_cap_usd': 'CAREER_TOTAL_CAP_USD',
    'input_rate': 'CAREER_INPUT_USD_PER_MTOK',
    'output_rate': 'CAREER_OUTPUT_USD_PER_MTOK',
}


class Changes(StrictModel):
    answer_provider: Literal['anthropic', 'meta'] | None = None
    answer_effort: Literal['low', 'medium'] | None = None
    meta_model_api_key: SecretStr | None = None
    model_provider: Provider | None = None
    codex_model: str | None = Field(default=None, pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$')
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    run_cap_usd: Amount | None = None
    total_cap_usd: Amount | None = None
    input_rate: Amount | None = None
    output_rate: Amount | None = None


class PublicSettings(StrictModel):
    answer_provider: str
    answer_effort: str
    meta_model_key_set: bool
    model_provider: Provider | None
    codex_available: bool
    codex_model: str
    model: str
    openai_model: str
    anthropic_key_set: bool
    anthropic_console_available: bool
    anthropic_console_connected: bool
    openai_key_set: bool
    gemini_model: str
    gemini_key_set: bool
    run_cap_usd: float | None
    total_cap_usd: float | None
    input_rate: float | None
    output_rate: float | None
    locked: list[str]
    read_only: bool
    live_enabled: bool
    submit_enabled: bool
    submit_switch_available: bool
    gmail_connected: bool
    gmail_configured: bool
    gmail_provider: GmailProvider
    composio_configured: bool


class SubmissionMode(StrictModel):
    enabled: StrictBool


def locked_fields():
    if os.getenv('CAREER_CONFIG_ENV_ONLY') == '1':
        return list(FIELDS)
    overrides = environment_settings()
    return [field for field, key in FIELDS.items() if key in overrides]


def amount(value):
    try:
        number = float(value)
        return number if math.isfinite(number) and number > 0 else None
    except (ValueError, TypeError):
        return None


def spending_defaults(values):
    total = amount(values.get('CAREER_TOTAL_CAP_USD'))
    defaults = {'CAREER_RUN_CAP_USD': str(min(1., total or 1.)), 'CAREER_TOTAL_CAP_USD': '10'}
    resolved = resolve_settings(values)
    model = resolved[PROVIDER_MODELS.get(resolved['CAREER_MODEL_PROVIDER'], 'CAREER_OPPORTUNITY_MODEL')]
    if model in MODEL_RATES:
        price_in, price_out = MODEL_RATES[model]
        defaults.update(CAREER_INPUT_USD_PER_MTOK=str(price_in), CAREER_OUTPUT_USD_PER_MTOK=str(price_out))
    return defaults


async def parse_changes(request):
    # FastAPI's standard validation response can echo credentials.
    try:
        changes = Changes.model_validate_json(await request.body() or b'{}')
    except ValidationError:
        raise HTTPException(422, 'Check the provider, model ID, API keys and positive dollar amounts.') from None
    if os.getenv('CAREER_ISOLATED_PROFILE') == '1' and changes.model_provider in ('codex', 'claude'):
        raise HTTPException(422, 'Use an account-specific API provider.')
    locked = locked_fields()
    updates = {}
    for field in changes.model_fields_set & FIELDS.keys():
        value = getattr(changes, field)
        if isinstance(value, SecretStr):
            value = value.get_secret_value().strip()
            if value and (not value.isascii() or not value.isprintable() or ' ' in value):
                raise HTTPException(422, 'Use a single API key without spaces.')
        if value in (None, ''):
            continue
        if field in locked:
            raise HTTPException(409, 'An environment setting controls this field.')
        updates[FIELDS[field]] = str(value)
    return updates


def settings_router(store):
    router = APIRouter(prefix='/settings')
    root = store.app_path.parent
    credentials.migrate(root)
    google = GoogleTools(root)
    router.include_router(gmail_router(google))
    provider_lock = Lock()
    codex_login = BrowserSignIn(codex_browser_login)
    anthropic_login = BrowserSignIn(partial(console_authorize, root))

    @router.get('')
    def read() -> PublicSettings:
        values = settings(root)
        locked = locked_fields()
        provider = values['CAREER_MODEL_PROVIDER']
        controlled = {FIELDS[field] for field in locked}
        for key, default in spending_defaults(values).items():
            if not values[key] and key not in controlled:
                values[key] = default
        return PublicSettings(
            answer_provider=values['CAREER_ANSWER_PROVIDER'] or 'anthropic',
            answer_effort=values['CAREER_ANSWER_EFFORT'] or 'low',
            meta_model_key_set=bool(values['META_MODEL_API_KEY'].strip()),
            model_provider=provider if provider in get_args(Provider) else None,
            codex_available=bool(shutil.which('codex')),
            codex_model=values['CAREER_CODEX_MODEL'],
            model=values['CAREER_OPPORTUNITY_MODEL'],
            openai_model=values['CAREER_OPENAI_MODEL'],
            anthropic_key_set=bool(values['ANTHROPIC_API_KEY'].strip()),
            anthropic_console_available=os.getenv('CAREER_ISOLATED_PROFILE') != '1' and bool(shutil.which('ant')),
            anthropic_console_connected=bool(values['CAREER_ANTHROPIC_CONSOLE_PROFILE']),
            openai_key_set=bool(values['OPENAI_API_KEY'].strip()),
            gemini_model=values['CAREER_GEMINI_MODEL'],
            gemini_key_set=bool(values['GEMINI_API_KEY'].strip()),
            run_cap_usd=amount(values['CAREER_RUN_CAP_USD']),
            total_cap_usd=amount(values['CAREER_TOTAL_CAP_USD']),
            input_rate=amount(values['CAREER_INPUT_USD_PER_MTOK']),
            output_rate=amount(values['CAREER_OUTPUT_USD_PER_MTOK']),
            locked=locked,
            read_only=len(locked) == len(FIELDS),
            live_enabled=values['CAREER_ALLOW_LIVE'] == '1',
            submit_enabled=submit_enabled(root),
            submit_switch_available=local_switch_available(),
            gmail_provider=google.gmail_settings().get('provider', 'direct'),
            composio_configured=ComposioGmail().configured,
            gmail_connected=google.status(refresh=False)['connected'],
            gmail_configured=(google.home / 'client_secret.json').is_file() or bool(packaged_client()),
        )

    @router.put('/submission')
    def change_submission(body: SubmissionMode) -> PublicSettings:
        try:
            save_local_switch(root, body.enabled)
        except (ValueError, OSError) as exc:
            message = str(exc) if isinstance(exc, ValueError) else 'The local submission setting could not be saved.'
            raise HTTPException(409, message) from None
        return read()

    @router.get('/cli')
    def cli_status():
        if os.getenv('CAREER_ISOLATED_PROFILE') == '1':
            return {}
        return {name: check_connection({'CAREER_MODEL_PROVIDER': name}).code for name in ('codex', 'claude')}

    def provider_updates(updates):
        if 'ANTHROPIC_API_KEY' in updates:
            return {**updates, 'CAREER_ANTHROPIC_CONSOLE_PROFILE': ''}
        return updates

    @router.post('/test')
    async def test_connection(request: Request) -> Connection:
        updates = provider_updates(await parse_changes(request))
        return await run_in_threadpool(check_connection, {**settings(root), **updates}, console_root=root)

    def save_provider(updates):
        if os.getenv('CAREER_CONFIG_ENV_ONLY') == '1':
            raise HTTPException(409, 'Provider files are disabled in environment-only mode.')
        with provider_lock:
            values = provider_settings(root)
            old_provider = settings(root)['CAREER_MODEL_PROVIDER']
            if updates.get('CAREER_MODEL_PROVIDER', old_provider) != old_provider:
                for key in ('CAREER_INPUT_USD_PER_MTOK', 'CAREER_OUTPUT_USD_PER_MTOK'):
                    values.pop(key, None)
            values.update(updates)
            effective = {**values, **environment_settings()}
            setup = updates.keys() & {'CAREER_MODEL_PROVIDER', 'META_MODEL_API_KEY', *(key for key, _ in API_KEYS.values())}
            if setup:
                for key, default in spending_defaults(effective).items():
                    if key not in effective:
                        values[key] = effective[key] = default
            run = amount(effective.get('CAREER_RUN_CAP_USD', ''))
            total = amount(effective.get('CAREER_TOTAL_CAP_USD', ''))
            if run and total and run > total:
                raise HTTPException(422, 'The per-run limit cannot exceed the total limit.')
            persist_provider(root, values)
        return read()

    @router.patch('')
    async def save(request: Request) -> PublicSettings:
        return save_provider(provider_updates(await parse_changes(request)))

    @router.post('/codex/sign-in')
    def start_codex():
        if os.getenv('CAREER_ISOLATED_PROFILE') == '1' or 'model_provider' in locked_fields():
            raise HTTPException(409, 'Local CLI sign-in is unavailable in this workspace.')
        connection = check_connection({'CAREER_MODEL_PROVIDER': 'codex'})
        if connection.ok:
            return {'status': 'signed_in'}
        if connection.code == 'missing_cli':
            raise HTTPException(409, 'Install Codex on this machine, then try again.')
        attempt = codex_login.begin()
        if not attempt:
            raise HTTPException(409, 'Could not open ChatGPT sign-in. Update Codex or use the terminal steps below.')
        return {'status': 'pending', **attempt}

    @router.get('/codex/sign-in/{attempt_id}')
    def poll_codex(attempt_id: str):
        return {'status': codex_login.status(attempt_id)}

    def allow_local_console():
        if (os.getenv('CAREER_ISOLATED_PROFILE') == '1'
                or {'model_provider', 'anthropic_api_key'}.intersection(locked_fields())
                or 'CAREER_ANTHROPIC_CONSOLE_PROFILE' in environment_settings()):
            raise HTTPException(409, 'Local Claude Console sign-in is unavailable in this workspace.')

    @router.post('/anthropic/sign-in')
    def start_anthropic():
        allow_local_console()
        if not shutil.which('ant'):
            raise HTTPException(409, 'Install the Anthropic CLI on this machine, then try again.')
        attempt = anthropic_login.begin()
        if not attempt:
            raise HTTPException(409, 'Could not open Claude Console sign-in. Update the Anthropic CLI and try again.')
        return {'status': 'pending', **attempt}

    @router.get('/anthropic/sign-in/{attempt_id}')
    def poll_anthropic(attempt_id: str):
        return {'status': anthropic_login.status(attempt_id)}

    @router.post('/anthropic/sign-in/{attempt_id}/activate')
    def activate_anthropic(attempt_id: str) -> PublicSettings:
        allow_local_console()
        if anthropic_login.status(attempt_id) != 'signed_in':
            raise HTTPException(409, 'Finish Claude Console sign-in first.')
        updates = {'CAREER_MODEL_PROVIDER': 'anthropic', 'CAREER_ANTHROPIC_CONSOLE_PROFILE': attempt_id}
        connection = check_connection({**settings(root), **updates}, console_root=root)
        if not connection.ok:
            raise HTTPException(409, connection.message)
        return save_provider(updates)

    @router.post('/connect')
    async def connect_provider(request: Request) -> PublicSettings:
        updates = provider_updates(await parse_changes(request))
        if not updates:
            raise HTTPException(422, 'Choose an AI service to connect.')
        config = {**settings(root), **updates}
        connection = await run_in_threadpool(check_connection, config, console_root=root)
        if not connection.ok:
            raise HTTPException(409, connection.message)
        if config != {**settings(root), **updates}:
            raise HTTPException(409, 'Settings changed during the check. Try connecting again.')
        return save_provider(updates)

    return router

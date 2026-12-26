"""Server-only provider configuration. Never return credentials to the browser."""
import json
import math
import os
import shutil
from pathlib import Path
from dotenv import dotenv_values

from . import credentials
from .file_io import atomic_write, private_fd

ROOT = Path(__file__).resolve().parents[3]
CODEX_SETUP = 'Install Codex CLI and run codex login --device-auth to sign in with ChatGPT.'
CLI_SETUP = {
    'codex': ('Codex CLI', CODEX_SETUP),
    'claude': ('Claude Code CLI', 'Install Claude Code CLI and run claude auth login with a Claude subscription.'),
}
API_KEYS = {'anthropic': ('ANTHROPIC_API_KEY', 'Anthropic'), 'openai': ('OPENAI_API_KEY', 'OpenAI'),
            'gemini': ('GEMINI_API_KEY', 'Gemini')}
PROVIDER_MODELS = {'openai': 'CAREER_OPENAI_MODEL', 'gemini': 'CAREER_GEMINI_MODEL', 'codex': 'CAREER_CODEX_MODEL'}
GEMINI = 'gemini-3.1-flash-lite'
HAIKU = 'claude-haiku-5-5'
# Standard USD per million tokens. Higher long-context tiers apply at reservation and settlement.
MODEL_RATES = {'gpt-4.1-mini': (.40, 1.60), GEMINI: (.25, 1.50), HAIKU: (.10, .50), 'claude-sonnet-4-6': (3., 15.),
               'claude-sonnet-5-5': (2., 10.), 'claude-opus-5-5': (4., 20.)}
KEYS = ('CAREER_ANSWER_PROVIDER', 'CAREER_ANSWER_EFFORT', 'META_MODEL_API_KEY', 'CAREER_ANTHROPIC_CONSOLE_PROFILE', 'OPENAI_API_KEY', 'CAREER_OPENAI_MODEL', 'GEMINI_API_KEY', 'CAREER_GEMINI_MODEL', 'CAREER_RESUME_GATE', 'CAREER_RESUME_GATE_MARGIN',
        'CAREER_MODEL_PROVIDER', 'CAREER_CODEX_MODEL', 'CAREER_CHECK_MODEL', 'CAREER_RECHECK_MODEL', 'CAREER_FINDER_MODEL', 'CAREER_PROMPT_CACHE','CAREER_INTERVIEW_MODEL', 'CAREER_PROFILE_IMPORT_MODEL', 'CAREER_TAILOR_MODEL', 'CAREER_COVER_MODEL',
        'CAREER_APPLICATION_MODEL', 'CAREER_JUDGMENT_MODEL', 'CAREER_MEMORY_MODEL', 'CAREER_WRITING_MODEL', 'ANTHROPIC_API_KEY', 'CAREER_OPPORTUNITY_MODEL', 'CAREER_ALLOW_LIVE',
        'CAREER_TOTAL_CAP_USD', 'CAREER_RUN_CAP_USD', 'CAREER_INPUT_USD_PER_MTOK',
        'CAREER_OUTPUT_USD_PER_MTOK')


def environment_settings():
    if os.getenv('CAREER_ISOLATED_PROFILE') == '1':
        return {}
    values = {}
    if os.getenv('CAREER_CONFIG_ENV_ONLY') != '1':
        for env_file in (ROOT / '.env', ROOT / 'backend' / '.env'):
            file_values = dotenv_values(env_file, interpolate=False)
            values.update({key: value for key, value in file_values.items()
                           if key in KEYS and value is not None and value.strip()})
    values.update({key: os.environ[key] for key in KEYS if key in os.environ})
    return values


def provider_settings(data_dir):
    path = data_dir / 'provider.json'
    if not path.exists() and not (credentials.NATIVE and path.with_suffix('.ref').exists()):
        return {}
    with credentials.locked(path):
        raw = {}
        if path.exists():
            with os.fdopen(private_fd(path), encoding='utf-8') as current:
                raw = json.load(current)
        values = {k: v for k, v in raw.items() if k in KEYS}
        if credentials.NATIVE:
            saved = json.loads(credentials.read(data_dir / credentials.PROVIDER) or '{}')
            if any(key in values and values[key] != value for key, value in saved.items()):
                raise credentials.CredentialError('Provider credentials differ. Resolve the conflict before retrying.')
            values.update(saved)
            if any(key.endswith('_API_KEY') for key in raw):
                _save_provider(path, values)
        return values


def _save_provider(path, values):
    if credentials.NATIVE:
        keys = {k: v for k, v in values.items() if k.endswith('_API_KEY')}
        if keys:
            credentials.write(path.parent / credentials.PROVIDER, json.dumps(keys))
            values = {k: v for k, v in values.items() if k not in keys}
    atomic_write(path, json.dumps(values))


def save_provider(data_dir, values):
    path = data_dir / 'provider.json'
    with credentials.locked(path):
        _save_provider(path, values)


def settings(data_dir=None):
    root = data_dir or Path(os.getenv('CAREER_DATA_DIR', ROOT / '.data'))
    values = {} if os.getenv('CAREER_CONFIG_ENV_ONLY') == '1' else provider_settings(root)
    values.pop('CAREER_ALLOW_LIVE', None)
    values.update(environment_settings())
    return resolve_settings(values)


def resolve_settings(values):
    resolved = {key: str(values.get(key, '')) for key in KEYS}
    resolved['CAREER_ALLOW_LIVE'] = resolved['CAREER_ALLOW_LIVE'] or '1'
    resolved['CAREER_MODEL_PROVIDER'] = resolved['CAREER_MODEL_PROVIDER'] or 'anthropic'
    resolved['CAREER_CODEX_MODEL'] = resolved['CAREER_CODEX_MODEL'] or 'gpt-6-luna'
    resolved['CAREER_OPENAI_MODEL'] = resolved['CAREER_OPENAI_MODEL'] or 'gpt-4.1-mini'
    resolved['CAREER_GEMINI_MODEL'] = resolved['CAREER_GEMINI_MODEL'] or GEMINI
    resolved['CAREER_OPPORTUNITY_MODEL'] = resolved['CAREER_OPPORTUNITY_MODEL'] or HAIKU
    resolved['CAREER_INTERVIEW_MODEL'] = resolved['CAREER_INTERVIEW_MODEL'] or resolved['CAREER_OPPORTUNITY_MODEL']
    for key in ('CAREER_TAILOR_MODEL', 'CAREER_COVER_MODEL', 'CAREER_PROFILE_IMPORT_MODEL',
                'CAREER_CHECK_MODEL', 'CAREER_RECHECK_MODEL', 'CAREER_FINDER_MODEL'):
        resolved[key] = resolved[key] or HAIKU
    return resolved


def model_provider(values):
    return values.get('CAREER_MODEL_PROVIDER') or 'anthropic'


def readiness(values=None, *, model_key='CAREER_OPPORTUNITY_MODEL'):
    v = values if values is not None else settings()
    provider = model_provider(v)
    missing = []
    finder = model_key == 'CAREER_FINDER_MODEL'
    model_key = PROVIDER_MODELS.get(provider, model_key)
    key_present = False
    if provider in API_KEYS:
        api_key, name = API_KEYS[provider]
        if provider == 'anthropic' and v.get('CAREER_ANTHROPIC_CONSOLE_PROFILE'):
            key_present = os.getenv('CAREER_ISOLATED_PROFILE') != '1' and bool(shutil.which('ant'))
            if not key_present:
                missing.append('Install the Anthropic CLI to connect your local Claude Console account.')
        else:
            key_present = bool(v.get(api_key, '').strip())
            if not key_present:
                missing.append(name + ' API key')
        if not v.get(model_key, '').strip():
            missing.append('Model ID')
    elif provider in CLI_SETUP:
        if os.getenv('CAREER_ISOLATED_PROFILE') == '1':
            missing.append('Use an account-specific API provider.')
        elif not shutil.which(provider):
            missing.append(CLI_SETUP[provider][1])
    else:
        missing.append('Unsupported model provider')
    numbers = {}
    for key, label in [('CAREER_INPUT_USD_PER_MTOK', 'Input token rate'), ('CAREER_OUTPUT_USD_PER_MTOK', 'Output token rate'),
                       ('CAREER_RUN_CAP_USD', 'Per-run spending limit'), ('CAREER_TOTAL_CAP_USD', 'Total spending limit')]:
        if provider not in API_KEYS:
            continue
        try:
            default = 1 if key == 'CAREER_RUN_CAP_USD' and finder else 0
            number = float(v.get(key) or default)
            if not math.isfinite(number) or number <= 0:
                raise ValueError()
            numbers[key] = number
        except (ValueError, TypeError):
            missing.append(label)
    if numbers.get('CAREER_RUN_CAP_USD', 0) > numbers.get('CAREER_TOTAL_CAP_USD', 0):
        missing.append('Run limit must not exceed total limit')
    configured = not missing
    if v.get('CAREER_ALLOW_LIVE') != '1':
        missing.append('Live calls are disabled on this server')
    return {'model_provider': provider, 'ready': not missing, 'configured': configured, 'key_present': key_present,
            'model': CLI_SETUP[provider][0] if provider == 'claude' else v.get(model_key) or 'Not configured', 'missing': missing,
            'run_cap': numbers.get('CAREER_RUN_CAP_USD', 0), 'total_cap': numbers.get('CAREER_TOTAL_CAP_USD', 0)}


def answer_provider(values=None):
    v = values if values is not None else settings()
    provider = v.get('CAREER_ANSWER_PROVIDER') or 'anthropic'
    effort = v.get('CAREER_ANSWER_EFFORT') or 'low'
    key = {'anthropic': 'ANTHROPIC_API_KEY', 'meta': 'META_MODEL_API_KEY'}.get(provider)
    if not key or not v.get(key, '').strip() or v.get('CAREER_ALLOW_LIVE') != '1':
        return None
    if provider == 'meta' and effort not in ('low', 'medium'):
        return None
    try:
        run, total = float(v['CAREER_RUN_CAP_USD']), float(v['CAREER_TOTAL_CAP_USD'])
    except (KeyError, ValueError):
        return None
    if 0 < run <= total and math.isfinite(total):
        return provider, effort

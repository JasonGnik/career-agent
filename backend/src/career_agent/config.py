"""Server-only provider configuration. Never return credentials to the browser."""
import json
import math
import os
import shutil
from pathlib import Path
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[3]
CODEX_SETUP = 'Install Codex CLI and run codex login --device-auth to sign in with ChatGPT.'
CLI_SETUP = {
    'codex': ('Codex CLI', CODEX_SETUP),
    'claude': ('Claude Code CLI', 'Install Claude Code CLI and run claude auth login with a Claude subscription.'),
}
API_KEYS = {'anthropic': ('ANTHROPIC_API_KEY', 'Anthropic'), 'openai': ('OPENAI_API_KEY', 'OpenAI')}
HAIKU = 'claude-haiku-5-5'
# Standard USD per million tokens. Higher long-context tiers apply at reservation and settlement.
MODEL_RATES = {'gpt-4.1-mini': (.40, 1.60), HAIKU: (.10, .50), 'claude-sonnet-4-6': (3., 15.),
               'claude-sonnet-5-5': (2., 10.), 'claude-opus-5-5': (4., 20.)}
KEYS = ('GEMINI_API_KEY', 'OPENAI_API_KEY', 'CAREER_OPENAI_MODEL', 'CAREER_RESUME_GATE', 'CAREER_RESUME_GATE_MARGIN',
        'CAREER_MODEL_PROVIDER', 'CAREER_CHECK_MODEL', 'CAREER_RECHECK_MODEL', 'CAREER_FINDER_MODEL', 'CAREER_PROMPT_CACHE','CAREER_INTERVIEW_MODEL', 'CAREER_PROFILE_IMPORT_MODEL', 'CAREER_TAILOR_MODEL', 'CAREER_COVER_MODEL',
        'CAREER_APPLICATION_MODEL', 'CAREER_JUDGMENT_MODEL', 'CAREER_MEMORY_MODEL', 'CAREER_WRITING_MODEL', 'TAVILY_API_KEY', 'CAREER_SEARCH_PROVIDER', 'ANTHROPIC_API_KEY', 'CAREER_OPPORTUNITY_MODEL', 'CAREER_ALLOW_LIVE',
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
    return json.loads(path.read_text()) if path.exists() else {}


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
    resolved['CAREER_OPENAI_MODEL'] = resolved['CAREER_OPENAI_MODEL'] or 'gpt-4.1-mini'
    resolved['CAREER_OPPORTUNITY_MODEL'] = resolved['CAREER_OPPORTUNITY_MODEL'] or HAIKU
    resolved['CAREER_INTERVIEW_MODEL'] = resolved['CAREER_INTERVIEW_MODEL'] or resolved['CAREER_OPPORTUNITY_MODEL']
    for key in ('CAREER_TAILOR_MODEL', 'CAREER_COVER_MODEL', 'CAREER_PROFILE_IMPORT_MODEL',
                'CAREER_CHECK_MODEL', 'CAREER_RECHECK_MODEL', 'CAREER_FINDER_MODEL'):
        resolved[key] = resolved[key] or HAIKU
    return resolved


def model_provider(values):
    return values.get('CAREER_MODEL_PROVIDER') or 'anthropic'


def readiness(values=None, *, require_search=True, model_key='CAREER_OPPORTUNITY_MODEL'):
    v = values if values is not None else settings()
    provider = model_provider(v)
    missing = []
    finder = model_key == 'CAREER_FINDER_MODEL'
    if provider == 'openai':
        model_key = 'CAREER_OPENAI_MODEL'
    if provider in API_KEYS:
        api_key, name = API_KEYS[provider]
        for key, label in [(api_key, name + ' API key'), (model_key, 'Model ID')]:
            if not v.get(key, '').strip():
                missing.append(label)
    elif provider in CLI_SETUP:
        if os.getenv('CAREER_ISOLATED_PROFILE') == '1':
            missing.append('Use an account-specific Anthropic or OpenAI API key.')
        elif not shutil.which(provider):
            missing.append(CLI_SETUP[provider][1])
    else:
        missing.append('Unsupported model provider')
    search_provider = v.get('CAREER_SEARCH_PROVIDER') or 'tavily'
    if require_search and provider != 'anthropic' and search_provider == 'anthropic':
        missing.append('Anthropic server-side search requires CAREER_MODEL_PROVIDER=anthropic. '
                       'For other providers, set CAREER_SEARCH_PROVIDER=tavily.')
    if require_search and search_provider not in ('tavily', 'anthropic'):
        missing.append('Search provider must be tavily or anthropic')
    if require_search and search_provider == 'tavily' and not v.get('TAVILY_API_KEY', '').strip():
        missing.append('Tavily API key')
    numbers = {}
    for key, label in [('CAREER_INPUT_USD_PER_MTOK', 'Input token rate'), ('CAREER_OUTPUT_USD_PER_MTOK', 'Output token rate'),
                       ('CAREER_RUN_CAP_USD', 'Per-run spending limit'), ('CAREER_TOTAL_CAP_USD', 'Total spending limit')]:
        if provider not in API_KEYS and not (require_search and key in ('CAREER_RUN_CAP_USD', 'CAREER_TOTAL_CAP_USD')):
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
    return {'model_provider': provider, 'ready': not missing, 'configured': configured, 'key_present': provider in API_KEYS and bool(v.get(api_key, '').strip()),
            'search_provider': search_provider, 'search_key_present': bool(v.get('TAVILY_API_KEY', '').strip()),
            'model': CLI_SETUP[provider][0] if provider in CLI_SETUP else v.get(model_key) or 'Not configured', 'missing': missing,
            'run_cap': numbers.get('CAREER_RUN_CAP_USD', 0), 'total_cap': numbers.get('CAREER_TOTAL_CAP_USD', 0)}

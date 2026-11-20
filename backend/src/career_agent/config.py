"""Server-only provider configuration. Never return credentials to the browser."""
import json
import math
import os
from pathlib import Path
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[3]
KEYS = ('CAREER_INTERVIEW_MODEL', 'CAREER_PROFILE_IMPORT_MODEL', 'CAREER_TAILOR_MODEL', 'CAREER_COVER_MODEL',
        'CAREER_APPLICATION_MODEL', 'CAREER_JUDGMENT_MODEL', 'CAREER_MEMORY_MODEL', 'CAREER_WRITING_MODEL', 'TAVILY_API_KEY', 'CAREER_SEARCH_PROVIDER', 'ANTHROPIC_API_KEY', 'CAREER_OPPORTUNITY_MODEL', 'CAREER_ALLOW_LIVE',
        'CAREER_TOTAL_CAP_USD', 'CAREER_RUN_CAP_USD', 'CAREER_INPUT_USD_PER_MTOK',
        'CAREER_OUTPUT_USD_PER_MTOK')


def settings():
    path = Path(os.getenv('CAREER_DATA_DIR', ROOT / '.data')) / 'provider.json'
    values = json.loads(path.read_text()) if path.exists() else {}
    # Read only this project's file, without exporting secrets to child processes.
    # Blank entries keep the optional setup-script value; explicit environment wins.
    file_values = dotenv_values(ROOT / '.env', interpolate=False)
    values.update({key: value for key, value in file_values.items()
                   if key in KEYS and value is not None and value.strip()})
    resolved = {key: os.getenv(key, str(values.get(key, ''))) for key in KEYS}
    for key in ('CAREER_INTERVIEW_MODEL', 'CAREER_PROFILE_IMPORT_MODEL'):
        resolved[key] = resolved[key] or resolved['CAREER_OPPORTUNITY_MODEL']
    for key in ('CAREER_TAILOR_MODEL', 'CAREER_COVER_MODEL'):
        resolved[key] = resolved[key] or resolved['CAREER_WRITING_MODEL'] or resolved['CAREER_OPPORTUNITY_MODEL']
    return resolved


def readiness(values=None, *, require_search=True):
    v = values if values is not None else settings()
    missing = []
    for key, label in [('ANTHROPIC_API_KEY', 'Anthropic API key'), ('CAREER_OPPORTUNITY_MODEL', 'Model ID')]:
        if not v.get(key, '').strip():
            missing.append(label)
    search_provider = v.get('CAREER_SEARCH_PROVIDER') or 'tavily'
    if require_search and search_provider not in ('tavily', 'anthropic'):
        missing.append('Search provider must be tavily or anthropic')
    if require_search and search_provider == 'tavily' and not v.get('TAVILY_API_KEY', '').strip():
        missing.append('Tavily API key')
    numbers = {}
    for key, label in [('CAREER_INPUT_USD_PER_MTOK', 'Input token rate'), ('CAREER_OUTPUT_USD_PER_MTOK', 'Output token rate'),
                       ('CAREER_RUN_CAP_USD', 'Per-run spending limit'), ('CAREER_TOTAL_CAP_USD', 'Total spending limit')]:
        try:
            number = float(v.get(key) or 0)
            if not math.isfinite(number) or number <= 0:
                raise ValueError()
            numbers[key] = number
        except (ValueError, TypeError):
            missing.append(label)
    if numbers.get('CAREER_RUN_CAP_USD', 0) > numbers.get('CAREER_TOTAL_CAP_USD', 0):
        missing.append('Run limit must not exceed total limit')
    configured = not missing
    if v.get('CAREER_ALLOW_LIVE') != '1':
        missing.append('Execution is paused until run behavior is reviewed')
    return {'ready': not missing, 'configured': configured, 'key_present': bool(v.get('ANTHROPIC_API_KEY', '').strip()),
            'search_provider': search_provider, 'search_key_present': bool(v.get('TAVILY_API_KEY', '').strip()),
            'model': v.get('CAREER_OPPORTUNITY_MODEL') or 'Not configured', 'missing': missing,
            'run_cap': numbers.get('CAREER_RUN_CAP_USD', 0), 'total_cap': numbers.get('CAREER_TOTAL_CAP_USD', 0)}

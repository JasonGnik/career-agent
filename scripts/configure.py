"""Interactive local setup; no API requests. Key input is hidden and never logged."""
import getpass
from career_agent.config import provider_settings, save_provider
import os
from pathlib import Path

root = Path(os.getenv('CAREER_DATA_DIR', Path(__file__).resolve().parents[1] / '.data'))
root.mkdir(mode=0o700, parents=True, exist_ok=True)
values = provider_settings(root)
key = getpass.getpass('Anthropic API key (hidden; blank keeps existing): ').strip()
if key:
    values['ANTHROPIC_API_KEY'] = key
for name, prompt in [('CAREER_OPPORTUNITY_MODEL', 'Exact model ID'), ('CAREER_INPUT_USD_PER_MTOK', 'Input USD per million tokens'),
                     ('CAREER_OUTPUT_USD_PER_MTOK', 'Output USD per million tokens'), ('CAREER_RUN_CAP_USD', 'Per-run spending limit USD'),
                     ('CAREER_TOTAL_CAP_USD', 'Total experiment spending limit USD')]:
    value = input(f'{prompt} [{values.get(name, "not set")}]: ').strip()
    if value:
        values[name] = value
values.pop('CAREER_ALLOW_LIVE', None)
save_provider(root, values)
print('Local configuration saved. No API requests sent. Configured providers are available by default.')

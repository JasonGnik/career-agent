"""Interactive local setup; no API requests. Key input is hidden and never logged."""
import argparse
import getpass
import json
import os
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument('--enable-after-review', action='store_true', help='Enable future UI runs after reviewing behavior and setting limits')
args = parser.parse_args()
root = Path(os.getenv('CAREER_DATA_DIR', Path(__file__).resolve().parents[1] / '.data'))
root.mkdir(mode=0o700, parents=True, exist_ok=True)
path = root / 'provider.json'
values = json.loads(path.read_text()) if path.exists() else {}
key = getpass.getpass('Anthropic API key (hidden; blank keeps existing): ').strip()
if key:
    values['ANTHROPIC_API_KEY'] = key
tavily_key = getpass.getpass('Tavily API key (hidden; blank keeps existing): ').strip()
if tavily_key:
    values['TAVILY_API_KEY'] = tavily_key
values.setdefault('CAREER_SEARCH_PROVIDER', 'tavily')
for name, prompt in [('CAREER_OPPORTUNITY_MODEL', 'Exact model ID'), ('CAREER_INPUT_USD_PER_MTOK', 'Input USD per million tokens'),
                     ('CAREER_OUTPUT_USD_PER_MTOK', 'Output USD per million tokens'), ('CAREER_RUN_CAP_USD', 'Per-run spending limit USD'),
                     ('CAREER_TOTAL_CAP_USD', 'Total experiment spending limit USD')]:
    value = input(f'{prompt} [{values.get(name, "not set")}]: ').strip()
    if value:
        values[name] = value
values['CAREER_ALLOW_LIVE'] = '1' if args.enable_after_review else '0'
# Atomically replace a private file; never put a key in shell arguments or browser state.
temporary = root / 'provider.json.tmp'
fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
os.fchmod(fd, 0o600)
with os.fdopen(fd, 'w') as f:
    json.dump(values, f)
os.replace(temporary, path)
print('Local configuration saved. No API requests sent. Execution ' + ('enabled if configuration is valid.' if args.enable_after_review else 'remains paused.'))

if (Path(__file__).resolve().parents[1] / '.env').exists():
    print('Root .env values take precedence. If it sets CAREER_ALLOW_LIVE=0, execution stays paused regardless of this script flag.')

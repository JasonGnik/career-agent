"""Load short per-ATS notes the generic walker uses for Next, upload, and sign-in."""
from pathlib import Path
import re

ROOT = Path(__file__).with_name('ats_skills')
KNOWN = ('workday', 'icims', 'taleo', 'oracle', 'successfactors', 'smartrecruiters',
         'jobvite', 'bamboohr', 'custom')
LINE = re.compile(r'^(account|next|upload|review):\s*(.+)$', re.I)


def load(ats: str) -> dict:
    name = ats if ats in KNOWN else 'custom'
    text = (ROOT / f'{name}.md').read_text(encoding='utf-8')
    skill = dict(ats=name, account='handoff', next=['Next', 'Continue'], upload='', review=[], notes=text)
    for raw in text.splitlines():
        if match := LINE.match(raw.strip()):
            key, value = match[1].casefold(), match[2].strip()
            if key == 'account':
                skill['account'] = value
            elif key == 'upload':
                skill['upload'] = value
            else:
                skill[key] = [part.strip() for part in value.split(',') if part.strip()]
    return skill


def propose(ats: str, observed_next: str) -> str | None:
    """Return a skill-file update when a run advanced with a Next label the file does not list."""
    skill = load(ats)
    label = ' '.join(observed_next.split())
    if not label or any(label.casefold() == item.casefold() for item in skill['next']):
        return None
    updated = ', '.join([*skill['next'], label])
    return re.sub(r'(?im)^next:\s*.+$', 'next: ' + updated, skill['notes'], count=1)

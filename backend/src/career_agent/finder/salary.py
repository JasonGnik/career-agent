"""Comparable salary evidence for feedback and source fields. Unknown units stay unknown."""
import re


ANNUAL = re.compile(r'\b(?:annual(?:ly)?|year(?:ly)?|yr|annum)\b', re.I)
USD = re.compile(r'\bUSD\b|US\$', re.I)
AMOUNT = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?k?'
PAY = re.compile(rf'(?:up to\s+|max(?:imum)?\s+)?({AMOUNT})(?:\s*(?:[-–—]|to)\s*({AMOUNT}))?', re.I)
LABELS = re.compile(r'\b(?:for this (?:role|position)|the|is|of|a|an|at|per|base|salary|pay|range|rate|USD)\b'
                    r'|US\$|[$/:]', re.I)


def normalize_pay_ranges(text):
    text = re.sub(rf'\bbetween\s+((?:(?:USD|CAD|EUR|GBP|US)\s*)?[$€£]?\s*{AMOUNT})\s+and\s+(?=[$€£]?\s*\d)',
                  r'\1–', text, flags=re.I)
    return re.sub(r'(?<![\w.,])(\d{2,3}(?:\.\d+)?)(?=\s*(?:[-–—]|to)\s*[$€£]?\s*\d{2,3}(?:\.\d+)?k\b)',
                  r'\1k', text, flags=re.I)


def fixed_base_salary(text):
    matches = re.findall(rf'\bbase salary for this (?:position|role) is (\$\s*{AMOUNT})(?=\.(?:\s|$)|$)', text, re.I)
    return matches[0] if len(matches) == 1 else ''


def amount(value):
    number = float(value.lower().removesuffix('k').replace(',', ''))
    return number * 1000 if value.lower().endswith('k') else number


def stated_maximum(text, us_dollars, pick=max):
    if not ANNUAL.search(text) or not (USD.search(text) or (us_dollars and '$' in text)):
        return None
    # Only a fixed amount, explicit cap or closed range qualifies. Extra wording
    # (e.g. "starting at", "OTE", "bonus", "CAD" or "+") keeps it unverified.
    amounts = LABELS.sub(' ', ANNUAL.sub(' ', text)).strip(' .')
    match = PAY.fullmatch(' '.join(amounts.split()))
    if not match:
        return None
    return pick(amount(value) for value in match.groups() if value)


def freehire_salary(row, enrichment):
    pay = row.get('salary')
    if not isinstance(pay, dict) or not any(pay.get(key) is not None for key in ('min', 'max')):
        pay = {key: enrichment.get('salary_' + key) for key in ('min', 'max', 'period', 'currency')}
    low, high = pay.get('min'), pay.get('max')
    if type(low) not in (int, float):
        low = None
    if type(high) not in (int, float):
        high = None
    if low is None and high is None:
        return None
    if low is None:
        band = f'up to {high}'
    elif high is None:
        band = f'from {low}'
    else:
        band = f'{low}–{high}'
    return ' '.join(v for v in (pay.get('currency'), band, pay.get('period')) if isinstance(v, str) and v)

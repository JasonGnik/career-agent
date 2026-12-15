"""Normalize spoken contact details before splitting an answer into sentences."""
import re

DIGITS = dict(zip('zero one two three four five six seven eight nine'.split(), '0123456789'))
DIGITS['oh'] = '0'
TOKEN = rf"(?:\d+|{'|'.join(DIGITS)})"
PHONE = re.compile(rf'(?<![\w.+-]){TOKEN}(?:[, -]+{TOKEN})+\b', re.I)
PART = r'[\w+-]+(?:[.][\w+-]+)*'
ADDRESS = re.compile(
    rf"(?<![\w.+-])(?P<user>{PART}(?:\s+(?:dot|underscore|dash|plus)\s+{PART})*)"
    rf"(?:\s+at\s+|\s*@\s*)(?P<domain>{PART}(?:\s+dot\s+{PART})*)(?![\w+-])", re.I,
)


def _phone(match):
    groups = re.findall(TOKEN, match[0].lower())
    number = ''.join(DIGITS.get(group, group) for group in groups)
    if len(number) == 10 or (len(number) == 11 and number.startswith('1')):
        return number
    return match[0]


def _email(match):
    punctuation = {'dot': '.', 'underscore': '_', 'dash': '-', 'plus': '+'}
    domain = re.sub(r'\s+dot\s+', '.', match['domain'], flags=re.I)
    if '.' not in domain or match['user'].lower() in ('me', 'it', 'work', 'working', 'job', 'employed'):
        return match[0]
    user = re.sub(r'\s+(dot|underscore|dash|plus)\s+', lambda m: punctuation[m[1].lower()],
                  match['user'], flags=re.I)
    return user + '@' + domain


def normalize_speech(text):
    text = re.sub(r'\b(?:reach|email|contact) me at (?=\S+ at )', 'email ', text, flags=re.I)
    text = re.sub(r"\b(?:i'm|i am) at (?=\S+ at )", '', text, flags=re.I)
    text = re.sub(r'(?<=\d)-(?=email\b|phone\b|address\b)', '. ', text, flags=re.I)
    text = ADDRESS.sub(_email, text)
    text = re.sub(r'\b(salary),\s+(expectation)\b', r'\1 \2', text, flags=re.I)
    text = re.sub(r'\b(minimum salary|salary expectation|minimum pay|expected salary)[.,] +(?=\$?\d)',
                  r'\1 ', text, flags=re.I)
    return PHONE.sub(_phone, text)

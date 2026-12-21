"""Compare employer titles without changing the user's saved search terms."""
import re

# PM can mean project, product or program manager. The picker disambiguates it.
_ABBREVIATIONS = {
    'sr': 'senior', 'jr': 'junior', 'mgr': 'manager',
    'tpm': 'technical program manager', 'csm': 'customer success manager',
    'fde': 'forward deployed engineer', 'fdse': 'forward deployed software engineer',
    'tam': 'technical account manager', 'swe': 'software engineer',
    'sre': 'site reliability engineer', 'rn': 'registered nurse',
    'sdr': 'sales development representative', 'bdr': 'business development representative',
}


def title_phrase(text: str) -> str:
    words = re.findall(r'[\w+#]+', text.casefold().replace('.', ''))
    return ' '.join(_ABBREVIATIONS.get(word, word) for word in words)


def matching_title(title: str, roles: list[str]) -> str | None:
    name = f' {title_phrase(title)} '
    return next((role for role in roles if (phrase := title_phrase(role)) and f' {phrase} ' in name), None)

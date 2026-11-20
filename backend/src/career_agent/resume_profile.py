"""Conservative, local contact extraction. Never replace a user's saved details."""
import re
from .applications import get_application_profile, save_application_profile


def autofill_profile(store, scope, document):
    text = document['text']
    header = text[:1800]
    found = {}
    emails = list(dict.fromkeys(re.findall(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', header)))
    if len(emails) == 1:
        found['email'] = emails[0]
    phones = list(dict.fromkeys(m.group().strip() for m in re.finditer(
        r'(?<!\d)(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?!\d)', header)))
    if len(phones) == 1:
        found['phone'] = phones[0]
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    # Use only the first header, never names from work history or references.
    name = re.split(r'[|•@]', lines[0])[0].strip() if lines else ''
    if len(lines) >= 3 and lines[0].isalpha() and lines[1].isalpha() and any('@' in x or re.search(r'\d{3}', x) for x in lines[2:5]):
        name = lines[0] + ' ' + lines[1]
    parts = name.split()
    excluded = {'resume', 'curriculum', 'vitae', 'experience', 'summary', 'professional', 'profile', 'contact'}
    if 2 <= len(parts) <= 4 and not excluded.intersection(name.lower().split()) and all(
            re.fullmatch(r"[^\W\d_][^\W\d_.'’-]*", p) for p in parts):
        found['first_name'] = parts[0]
        found['last_name'] = ' '.join(parts[1:])
    profile = get_application_profile(store, scope)
    added = {k: v for k, v in found.items() if not profile.get(k)}
    if added:
        save_application_profile(store, scope, {**profile, **added})
        store.put(scope, 'profile_extraction', document['id'], {
            'source_id': document['id'], 'fields': list(added), 'method': 'local_contact_parser_v1'})
    return list(added)

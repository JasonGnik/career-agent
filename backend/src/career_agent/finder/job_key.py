"""Finder's secondary identity for the same vacancy advertised at different URLs."""
import hashlib
import re
import unicodedata

from ..job_identity import canonical_posting


def job_key(company, title, url='', provider_id=''):
    parts = []
    lost_letters = False
    for value in (company, title):
        folded = unicodedata.normalize('NFKD', value.casefold()).replace('c++', 'cplusplus').replace('c#', 'csharp')
        lost_letters |= any(c.isalpha() and not c.isascii() for c in folded)
        parts.append('-'.join(re.findall(r'[a-z0-9]+', folded.encode('ascii', 'ignore').decode())))
    slug = '_'.join(parts)
    if lost_letters or not all(parts):
        identity = provider_id or canonical_posting(url) or (company + '\n' + title)
        slug += '-' + hashlib.sha256(identity.encode()).hexdigest()[:16]
    if len(slug) > 120:
        slug = slug[:103].rstrip('-_') + '-' + hashlib.sha256(slug.encode()).hexdigest()[:16]
    return slug

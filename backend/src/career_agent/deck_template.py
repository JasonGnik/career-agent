"""Render the saved, candidate-authored Apply letter using posting values."""
import re

from .cover_letter import posting_context, posting_fact
from .deck_defaults import default_file
from .posting_guard import clean_posting

LEGACY_SLOTS = re.compile(r'\{(?:reason|proof)\}|^## Proof points[ \t]*$', re.M)


def grams(text, size=5):
    words = re.findall(r"\w+", text.casefold())
    return set(zip(*(words[i:] for i in range(size))))


def template_letter(path, job, name, fields):
    fallback = default_file('letter-template.md')
    flags = []
    try:
        body = (path if path.is_file() else fallback).read_text(encoding='utf-8').strip('\n')
        if LEGACY_SLOTS.search(body):
            body = fallback.read_text(encoding='utf-8').strip('\n')
            flags.append('Cover letter uses the bundled template. Remove the legacy reason and proof slots to use your saved version.')
        if not body.strip():
            return '', ['Cover letter template is empty. Edit the saved template or enter a letter here.']
    except (OSError, UnicodeError):
        return '', ['Cover letter template needs review. Check the file and its UTF-8 encoding.']

    posting = posting_context(job)
    posting['description'], _ = clean_posting(posting['description'])
    posting['letter_fields'] = [f.model_dump(include={'label', 'description'}) for f in fields]
    instructions = posting_fact(posting)['quote']
    if re.search(r'\b(?:do not|don.t) (?:include|submit|attach) (?:a |your )?cover letter\b|'
                 r'\bhandwritten cover letter\b', instructions, re.I):
        return '', ['Cover letter left blank. Review the employer’s writing instructions.']
    if '{name}' in body and not name:
        flags.append('Cover letter needs your name in the signature.')
    slots = dict(company=job['company'], role=job['title'], name=name)
    return re.sub(r'\{(company|role|name)\}', lambda m: slots[m[1]], body), flags

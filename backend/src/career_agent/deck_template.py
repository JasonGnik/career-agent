"""Render the saved, candidate-authored Apply letter using posting values."""
import re

from .applications import letter_tone
from .cover_letter import posting_context, posting_fact
from .deck_defaults import default_file
from .posting_guard import clean_posting

LEGACY_SLOTS = re.compile(r'\{(?:reason|proof)\}|^## Proof points[ \t]*$', re.M)
WHY_TEAM = "I’d welcome a conversation about {company}’s priorities for the team and where my experience could help."
VOICES = {
    'warm': """Hello {company} team,

I’m excited to apply for the {role} position. I’d love to hear what you’re working on and talk about where my experience could help.

Thanks for taking the time to read my application.

Best,
{name}""",
    'formal': """Dear {company} hiring committee,

Please consider my application for the {role} position. I would welcome the opportunity to discuss how my experience aligns with your requirements.

Thank you for your consideration.

Sincerely,
{name}""",
}


def letter_template(path, profile):
    if path.is_file():
        return path.read_text(encoding='utf-8').removesuffix('\n')
    return (VOICES.get(letter_tone(profile.get('cover_letter_voice')))
            or default_file('letter-template.md').read_text(encoding='utf-8').strip('\n'))


def grams(text, size=5):
    words = re.findall(r"\w+", text.casefold())
    return set(zip(*(words[i:] for i in range(size))))


def resolved_template(path, profile):
    flags = []
    try:
        body = letter_template(path, profile)
        if LEGACY_SLOTS.search(body):
            body = default_file('letter-template.md').read_text(encoding='utf-8').strip('\n')
            flags.append('Cover letter uses the bundled template. Remove the legacy reason and proof slots to use your saved version.')
        if not body.strip():
            return '', ['Cover letter template is empty. Edit the saved template or enter a letter here.']
    except (OSError, UnicodeError, ValueError):
        return '', ['Cover letter template needs review. Check the file and its UTF-8 encoding.']
    return body, flags


def template_letter(path, job, profile, fields):
    return render_letter(resolved_template(path, profile), job, profile, fields)


def keeps_card_letter(card):
    return card.get('letter_edited') or any(
        answer['reason'] == 'Reviewed letter.' for answer in (card.get('answers') or {}).values()
    )


def render_letter(template, job, profile, fields):
    if profile.get('cover_letters') is False:
        return '', []
    name = ' '.join(profile[k] for k in ('first_name', 'last_name') if profile.get(k))
    body, flags = template
    flags = list(flags)
    if not body:
        return '', flags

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
    slots['why_team'] = WHY_TEAM.format(**slots)
    return re.sub(r'\{(company|role|name|why_team)\}', lambda m: slots[m[1]], body), flags

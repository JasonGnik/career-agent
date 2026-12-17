"""Read the same scoped resume evidence for the profile disclosure and local search."""
import json
import re
from collections import Counter

from ..profile_facts import profile_facts
from ..posting_guard import clean_posting
from ..profile_import import EMAIL, PHONE
from ..profile_projection import usable
from ..relevance import qualifications
from .rule_profile import Profile

NO_PROFILE = 'Upload your resume first. Finder uses it to prioritize search results.'
OTHER_PHONE = re.compile(r'(?<!\w)(?:\+\d(?:[ ().-]*\d){7,14}|\d{10,11})(?!\w)')


def ranking_profile(profile: Profile, facts: list[dict]) -> Profile:
    """Use selected résumé skills for this ranking without copying them into saved answers."""
    skills = [f['value'] for f in facts if f['key'].startswith('skills.') and isinstance(f['value'], str)]
    return profile.model_copy(update={'skills': list(dict.fromkeys(profile.skills + skills))})


def redactor(rows):
    contact_keys = {'identity.email', 'identity.phone', 'identity.linkedin_url', 'identity.github_url'}
    contacts = {f['value'] for f in rows if f['key'] in contact_keys and isinstance(f['value'], str) and f['value']}

    def clean(value):
        if isinstance(value, str):
            for contact in contacts:
                value = value.replace(contact, '[redacted]')
            return OTHER_PHONE.sub('[redacted]', PHONE.sub('[redacted]', EMAIL.sub('[redacted]', value)))
        if isinstance(value, list):
            return [clean(item) for item in value]
        if isinstance(value, dict):
            return {clean(k): clean(v) for k, v in value.items()}
        return value

    return clean


def judge_facts(rows, *, interview_examples=False):
    clean = redactor(rows)
    selected = qualifications(rows)
    if interview_examples:
        selected.extend({k: f[k] for k in ('id', 'key', 'value', 'quote', 'source_kind', 'source_ref')} for f in rows
                        if usable(f) and f['source_kind'] in ('interview', 'user_edit')
                        and f['key'].startswith(('stories.', 'skill_evidence.')))
    facts = []
    for fact in selected:
        # Bullet keys include a slug of the original text. The ID already identifies the source.
        key = fact['key'].partition('.bullet.')[0] + '.bullet' if '.bullet.' in fact['key'] else fact['key']
        facts.append({**fact, 'key': clean(key), 'value': clean(fact['value']), 'quote': clean(fact['quote'])})
    return facts


def profile_summary(store, scope, *, interview_examples=False):
    with store.db() as db:
        db.execute('BEGIN')
        rows = profile_facts(store, scope, db=db)
        selection = db.execute("""SELECT payload
            FROM records WHERE scope=? AND kind='settings' AND id='finder_resume'""", (scope,)).fetchone()
    if selection:
        document = json.loads(selection['payload'])
    else:
        # Older uploads have a document fact but no selection record.
        last = next((f for f in reversed(rows) if f['key'].startswith('document.resume.') and usable(f)), {})
        document = {'document_id': last.get('source_ref'), 'name': last.get('value'), 'imported_at': last.get('created_at')}
    if doc_id := document['document_id']:
        rows = [f for f in rows if f['source_kind'] != 'resume' or f['source_ref'] == doc_id]
    return {
        'resume_name': document['name'],
        'imported_at': document['imported_at'],
        'updated_at': max((f['updated_at'] for f in rows), default=None),
        'counts': dict(Counter(f['category'] for f in rows if usable(f))),
        'facts': judge_facts(rows, interview_examples=interview_examples),
    }


def interview_voice(store, scope):
    """Use work and preference phrasing for tone. Keep contact and disclosure turns out."""
    interview = store.get(scope, 'settings', 'interview') or {}
    topics = {'target_roles', 'skills', 'years.experience', 'experience_summary', 'current_duties', 'previous_duties'}
    turns = [t['message'] for t in interview.get('turns', [])
             if set(t.get('changes', [])) & topics and t.get('message')]
    turns += [t['text'] for t in interview.get('session', {}).get('answers', [])
              if set(t.get('keys', [])) & topics and t.get('text')]
    clean = redactor(profile_facts(store, scope))
    samples = []
    for text in reversed(turns):
        if 6 <= len(text.split()) <= 100:
            sample, flagged = clean_posting(clean(text))
            if sample and not flagged:
                samples.append(sample)
        if len(samples) == 3:
            break
    return '\n'.join(reversed(samples))[:1200]

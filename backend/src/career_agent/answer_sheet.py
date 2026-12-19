"""Render the active, scoped candidate ledger before the variable form suffix."""
import hashlib
import json

from .deck_answers import eligibility_country, private_profile, profile_filename
from .profile_facts import profile_facts
from .profile_projection import flatten_application, usable


def fact_sheet(store, scope):
    rows = profile_facts(store, scope)
    facts = []

    def add(key, value, source, uid=None):
        if key.startswith('application.answer_preferences.'):
            return
        identifier = uid or hashlib.sha256(json.dumps([key, value], sort_keys=True).encode()).hexdigest()
        facts.append(dict(id=identifier[:12], key=key, value=value, source=source))

    private = private_profile(store.app_path.parent / profile_filename(store, scope))
    supplied = private.model_dump(exclude_unset=True)
    if isinstance(supplied.get('location'), dict):
        supplied.update(supplied.pop('location'))
    overrides = flatten_application(supplied)
    for field, key in [('work_authorized_us', 'work_authorization'), ('needs_sponsorship', 'visa_sponsorship')]:
        if supplied.get(field) is not None:
            overrides['application.' + key + '.United States'] = supplied[field]
    if private.date_of_birth:
        overrides['identity.date_of_birth'] = private.date_of_birth
    blocked = {r['key'] for r in rows if r['status'] in ('conflict', 'declined')}
    for key, value in sorted(overrides.items()):
        if key not in blocked:
            add(key, value, 'apply_profile')
    for row in rows:
        if row['key'] in blocked or row['key'] in overrides or not usable(row) or row['status'] != 'active':
            continue
        key = row['key']
        if key.startswith('document.'):
            continue
        if '.bullet.' in key:
            key = key.partition('.bullet.')[0] + '.bullet'
        value = row['value']
        if key.startswith('application.answers.'):
            value = dict(question=key.removeprefix('application.answers.'), answer=value)
            key = 'application.saved.' + row['id'][:12]
        elif key.startswith('application.response.') and row['source_kind'] == 'interview':
            value = dict(question=row['source_ref'], answer=value)
        add(key, value, row['source_kind'], row['id'])
    for uid in sorted({r['source_ref'] for r in rows if r['source_kind'] == 'resume' and usable(r)}):
        doc = store.get(scope, 'document', uid)
        if doc and doc.get('text') and not doc.get('withdrawn_fact_ids'):
            add('document.resume', doc['text'], 'resume')
    interview = store.get(scope, 'settings', 'interview') or {}
    if interview:
        turns = interview.get('turns', [])
        answers = (interview.get('session') or {}).get('answers', [])
        texts = [t.get('message') or t.get('text') for t in [*turns, *answers] if isinstance(t, dict)]
        if any(texts):
            add('interview.answers', '\n'.join(dict.fromkeys(filter(None, texts))), 'interview')
    for memory in sorted(store.all(scope, 'apply_answer'), key=lambda m: m['id']):
        if memory.get('approved_at') and memory.get('question') and memory.get('answer'):
            add('memory.' + memory['id'], dict(question=memory['question'], answer=memory['answer']), 'approved')
    if len({f['id'] for f in facts}) != len(facts):
        raise ValueError('Ambiguous fact identifiers')
    return facts


def form_questions(form, job):
    country = eligibility_country(form, job)
    return [dict(id=f.id, label=f.label, description=f.description, country=country,
                 options=[option.label for option in f.options], type=f.type)
            for f in form.fields if f.type not in ('file', 'hidden', 'unsupported')]

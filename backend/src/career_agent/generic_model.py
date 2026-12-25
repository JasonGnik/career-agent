"""Ask a cheap text model only for fields the existing drafts left blank."""
import hashlib
import json

from .answer_provider import cost_usd, request_answers
from .ats_drafting import Answer
from .config import answer_provider, settings

MODEL = 'claude-haiku-5-5'
KIND = 'generic_field_answer'
RESERVE_USD = 0.01


def signature(field) -> str:
    payload = dict(label=field.label, type=field.type, required=field.required,
                   options=[option.label for option in field.options])
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _cached(store, scope, key):
    if not store:
        return None
    row = store.get(scope, KIND, key)
    return row.get('value') if row else None


def _remember(store, scope, key, value):
    if store and value:
        store.put(scope, KIND, key, {'value': value})


def ask_haiku(questions, facts):
    provider = answer_provider()
    if not provider or provider[0] != 'anthropic':
        raise ValueError('The cheap answer model is not configured.')
    answers, usage = request_answers('anthropic', 'low', facts, questions, '')
    return {item.field_id: item.answer for item in answers}, usage


def fill_missing(form, draft, profile, *, store=None, scope='', run_id='', ask=None,
                 run_cap=1.0, total_cap=1.0):
    """Fill blank required fields. Cached signatures skip the model. Spend uses the ledger."""
    answers = dict(draft.answers)
    pending = []
    for field in form.fields:
        if answers[field.id].value or field.file_upload or field.type in ('hidden', 'unsupported', 'file'):
            continue
        if not field.required:
            continue
        key = signature(field)
        if cached := _cached(store, scope, key):
            answers[field.id] = Answer(value=cached, source='model cache', needs_review=True,
                                       reason='Reused a cached model answer. Check it.')
            continue
        pending.append(field)
    if not pending:
        return draft.model_copy(update={'answers': answers})
    questions = [dict(id=field.id, label=field.label, description=field.description,
                      options=[option.label for option in field.options]) for field in pending]
    facts = {key: profile.get(key) for key in ('full_name', 'email', 'phone', 'location') if profile.get(key)}
    caller = ask or ask_haiku
    charge = None
    if store and run_id:
        charge = store.reserve(scope, run_id, RESERVE_USD, total_cap, run_cap)
    try:
        proposed, usage = caller(questions, facts)
    except Exception:
        if charge:
            store.settle(scope, charge, 0)
        raise
    if charge:
        actual = cost_usd('anthropic', usage) if usage else 0
        store.settle(scope, charge, actual)
    for field in pending:
        value = (proposed or {}).get(field.id) or ''
        if field.options and value and value not in {option.label for option in field.options} | {option.value for option in field.options}:
            value = ''
        if value:
            answers[field.id] = Answer(value=value, source='model', needs_review=True,
                                       reason='A text model proposed this answer. Check it.')
            _remember(store, scope, signature(field), value)
    return draft.model_copy(update={'answers': answers})


def configured():
    return bool(answer_provider(settings()))


def live_model(store, scope, run_id):
    """Ledger settings for a live walk. None when the cheap model is not configured."""
    if not store or not configured():
        return None
    config = settings(store.app_path.parent)
    return dict(store=store, scope=scope, run_id=run_id or 'generic-walk',
                run_cap=float(config.get('CAREER_RUN_CAP_USD') or 1),
                total_cap=float(config.get('CAREER_TOTAL_CAP_USD') or 1))

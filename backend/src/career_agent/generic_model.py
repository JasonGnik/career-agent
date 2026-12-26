"""Ask the configured answer model only for blank required fields."""
import hashlib
import json
from datetime import date

from .answer_fill import verified_answers
from .answer_provider import Answers, RULES, cost_usd, request_answers
from .answer_sheet import fact_sheet
from .ats_consent import human_only
from .ats_drafting import Answer, Draft, outside_applicant_section
from .ats_schema import coverage
from .codex_provider import CodexProvider
from .config import answer_provider, model_provider, readiness, settings
from .deck_answers import memory_key

KIND = 'generic_field_answer'
RESERVE_USD = 0.01


def signature(field, context='') -> str:
    payload = dict(context=context, field=field.model_dump(exclude={'id'}))
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _codex_facts(store, scope, fields, profile):
    reusable = {f'memory.{key}' for field in fields if (key := memory_key(field, ''))}
    facts = []
    for row in fact_sheet(store, scope):
        key = row['key']
        if key.startswith(('document.', 'interview.answers', 'application.eeo.')):
            continue
        if key.startswith('memory.'):
            if key not in reusable:
                continue
            row = dict(row, key='application.saved.' + row['id'])
        facts.append(row)
    if not facts:
        facts = [dict(id=key, key='identity.' + key, value=profile[key], source='apply_profile')
                 for key in ('first_name', 'last_name', 'email', 'phone', 'location') if profile.get(key)]
    return facts


def _ask_codex(store, scope, run_id, facts, questions, targets, today):
    provider = CodexProvider(store, scope, run_id)
    payload = dict(facts=facts, questions=questions, today=today.isoformat())
    reply = provider.generate([dict(role='user', content=json.dumps(payload))],
                              [dict(name='fill_answers', input_schema=Answers.model_json_schema())],
                              RULES, stage='application_answer_judgment', output_limit=8192)
    proposals = Answers.model_validate(reply.blocks[0]['input']).answers
    return verified_answers(facts, questions, proposals, targets, today)


def ask_haiku(questions, facts):
    provider = answer_provider()
    if not provider or provider[0] != 'anthropic':
        raise ValueError('The cheap answer model is not configured.')
    answers, usage = request_answers('anthropic', 'low', facts, questions, '')
    return {item.field_id: item.answer for item in answers}, usage


def _metered_answers(store, scope, run_id, total_cap, run_cap, ask, questions, facts, pending):
    caller = ask or ask_haiku
    charge = store.reserve(scope, run_id, RESERVE_USD, total_cap, run_cap) if store and run_id else None
    try:
        proposed, usage = caller(questions, facts)
    except Exception:
        if charge:
            store.settle(scope, charge, 0)
        raise
    if charge:
        store.settle(scope, charge, cost_usd('anthropic', usage) if usage else 0)
    proposals = {}
    for key, field in pending.items():
        value = (proposed or {}).get(key)
        if value and (not field.options or any(value in (o.label, o.value) for o in field.options)):
            proposals[key] = Answer(value=value)
    return proposals


def fill_missing(form, draft, profile, *, store=None, scope='', run_id='', ask=None,
                 run_cap=1.0, total_cap=1.0, provider='anthropic'):
    """Fill blank required fields. Reuse only same-posting, same-evidence proposals."""
    answers = dict(draft.answers)
    fields = [field for field in form.fields if field.required and not answers[field.id].value
              and not field.file_upload and field.type not in ('hidden', 'unsupported', 'file')]
    if provider == 'codex':
        fields = [field for field in fields if not (field.survey or human_only(field)
                  or outside_applicant_section(field) or field.control_id == 'account-gate')]
    if not fields:
        return draft
    today = date.today()
    if provider == 'codex':
        facts = _codex_facts(store, scope, fields, profile)
    else:
        facts = {key: profile.get(key) for key in ('full_name', 'email', 'phone', 'location') if profile.get(key)}
    context = [form.ats, form.board, form.job_id, provider, today.isoformat(), facts]
    pending = {}
    for field in fields:
        key = signature(field, context)
        cached = store.get(scope, KIND, key) if store else None
        if cached:
            answers[field.id] = Answer.model_validate(cached).model_copy(update={'source': 'model cache'})
        else:
            pending[field.id] = field
    if pending:
        questions = [dict(id=f.id, label=f.label, description=f.description, type=f.type,
                          options=[option.label for option in f.options]) for f in pending.values()]
        if provider == 'codex':
            proposals = _ask_codex(store, scope, run_id, facts, questions, pending, today)
        else:
            proposals = _metered_answers(store, scope, run_id, total_cap, run_cap, ask, questions, facts, pending)
        for key, answer in proposals.items():
            answers[key] = answer.model_copy(update=dict(source='model', needs_review=True,
                                                        reason='A text model proposed this answer. Check it.'))
            if store:
                store.put(scope, KIND, signature(pending[key], context), answers[key].model_dump())
    filled = {key for key, answer in answers.items() if answer.value}
    return Draft(answers=answers, **coverage(form.fields, filled))


def live_model(store, scope, run_id):
    """Use the subscription CLI when selected. It records usage without reserving API credit."""
    if not store:
        return None
    config = settings(store.app_path.parent)
    options = dict(store=store, scope=scope, run_id=run_id or 'generic-walk')
    if model_provider(config) == 'codex':
        return dict(options, provider='codex') if readiness(config)['ready'] else None
    selected = answer_provider(config)
    if selected and selected[0] == 'anthropic':
        return dict(options, run_cap=float(config['CAREER_RUN_CAP_USD']),
                    total_cap=float(config['CAREER_TOTAL_CAP_USD']))

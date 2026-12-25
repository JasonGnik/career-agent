"""Meter and validate a single Review request. Never expose private evidence text."""
import json

import httpx

from .answer_provider import Answer as Proposal, InvalidAnswers, cost_usd, request_answers
from .answer_validation import validate_answers
from .application_judgment import eligibility_question, question_category
from .ats_consent import human_only
from .ats_drafting import Answer, compatible_answer, outside_applicant_section
from .config import answer_provider, settings
from .deck_age import age_requirement
from .deck_answers import cover_field, narrative_question, remembered_choice
from .intake_claims import valid_value

CALCULATED = 'Calculated from cited dates.'


def factual(field, job):
    if (field.survey or field.file_upload or field.alternative_group or human_only(field)
            or field.type in ('unsupported', 'file', 'hidden')
            or eligibility_question(field) or outside_applicant_section(field) or cover_field(field)):
        return False
    if question_category(field.label) in ('demographic', 'consent', 'salary') and not age_requirement(field):
        return False
    return not narrative_question(field, job['company'])


def fill(store, scope, run_id, provider, facts, questions, targets, today):
    config = settings(store.app_path.parent)
    if answer_provider(config) != provider:
        raise ValueError('Answer settings changed')
    name, effort = provider
    # Reserve one token per UTF-8 byte plus schema/instructions and the full generation.
    size = len(json.dumps([facts, questions]).encode()) + 4096
    limit = 8192
    amounts = dict(input_tokens=size, output_tokens=limit)
    if name == 'anthropic':
        amounts.update(input_tokens=0, cache_creation_input_tokens=size)
    amount = cost_usd(name, amounts)
    charge = store.reserve(scope, run_id, amount, float(config['CAREER_TOTAL_CAP_USD']), float(config['CAREER_RUN_CAP_USD']))
    store.event(scope, run_id, 'request_started', dict(charge_id=charge, provider=name, tool='fill_answers'))
    key = 'META_MODEL_API_KEY' if name == 'meta' else 'ANTHROPIC_API_KEY'
    try:
        answers, usage = request_answers(name, effort, facts, questions, today.isoformat(), limit, api_key=config[key])
    except InvalidAnswers as exc:
        store.settle(scope, charge, cost_usd(name, exc.usage))
        raise
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (400, 401, 403, 429):
            store.settle(scope, charge, 0)
        raise
    store.settle(scope, charge, cost_usd(name, usage))
    store.event(scope, run_id, 'answer_usage', dict(provider=name, usage=usage))
    return verified_answers(facts, questions, answers, targets, today)


def revalidate_answers(facts, questions, stored, targets, today):
    proposals = []
    for uid, field in targets.items():
        answer = stored[uid]
        value = answer['value']
        if isinstance(value, list):
            if len(value) != 1:
                continue
            value = value[0]
        if field.type in ('single_select', 'multi_select'):
            labels = [o.label for o in field.options if o.value == value]
            if len(labels) != 1:
                continue
            value = labels[0]
        if value:
            proposals.append(Proposal(field_id=uid, answer=value, derived=answer['reason'] == CALCULATED,
                                      fact_ids=[row['id'] for row in answer['evidence']]))
    return verified_answers(facts, questions, proposals, targets, today)


def verified_answers(facts, questions, answers, targets, today):
    by_id = {f['id']: f for f in facts}
    proposals = {}
    for uid, item in validate_answers(facts, questions, answers, today).items():
        field = targets.get(uid)
        if not field or not compatible_answer(field.type, item.answer):
            continue
        if field.type not in ('boolean', 'single_select', 'multi_select') and not valid_value(field, item.answer):
            continue
        if value := remembered_choice(field, item.answer):
            evidence = [dict(id=i, key=by_id[i]['key'], source_kind=by_id[i]['source']) for i in item.fact_ids]
            proposals[uid] = Answer(value=value, source='profile.ai', needs_review=False, evidence=evidence,
                                    reason=CALCULATED if item.derived else 'Verified against cited profile facts.')
    return proposals

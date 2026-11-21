"""Operator-visible forecasting. Actual spending is still guarded by provider reservations."""
import json
import os
from math import ceil

from ..employer_boards import board_plan
from ..providers import BudgetStop, token_rates
from ..tavily_search import BASIC_CREDIT_USD
from ..claim_checker import HAIKU
from .finder import SCOPE
from .materials import qualifications

PAID = {'ingest', 'finder', 'rejudge', 'rejudge-all', 'tailor', 'compare', 'gap'}


def application_forecast(config, profile, posting_chars):
    """Scenario, not reservation. Expose the token assumptions alongside each dollar figure."""
    facts = qualifications(profile.get('facts', []))
    fact_tokens = ceil(len(json.dumps(facts)) / 3)
    posting = ceil(posting_chars / 3)
    voice = ceil(len(json.dumps(profile.get('voice_samples', []))) / 3)
    editable = sum('.bullet.' in f['key'] or f['key'].startswith('skills.') or f['key'] == 'profile.summary' for f in facts)
    changed = max(1, ceil(editable / 2))
    writer, cover = config['CAREER_TAILOR_MODEL'], config['CAREER_COVER_MODEL']
    checker = config.get('CAREER_RECHECK_MODEL') or HAIKU
    stages = {}
    def add(stage, model, input_tokens, output_tokens, calls=1):
        ir, out = token_rates(model, float(config['CAREER_INPUT_USD_PER_MTOK']),
                              float(config['CAREER_OUTPUT_USD_PER_MTOK']), input_tokens)
        stages[stage] = dict(model=model, calls=calls, input_tokens=calls * input_tokens,
                             output_tokens=calls * output_tokens,
                             usd=calls * (input_tokens * ir + output_tokens * out) / 1e6)
    add('requirements', HAIKU, min(posting, 2200) + 2*fact_tokens + 900, 1600)
    add('resume_writer', writer, fact_tokens + 2200, 1000, 2)
    add('resume_check', config.get('CAREER_CHECK_MODEL') or HAIKU, 1600 + changed * 180, changed * 180, 2)
    add('resume_recheck', checker, 1000 + changed * 90, changed * 90, 2)
    if config.get('CAREER_RESUME_GATE', os.getenv('CAREER_RESUME_GATE')) != '0':
        # Cold posting, base and final proposal. Cache hits reduce actual charges.
        add('resume_gate', HAIKU, 8000, 1800, 2)
        add('resume_gate_posting', HAIKU, 3500, 900)
    add('letter_instructions', HAIKU, posting + 500, 300)
    add('cover_writer', cover, min(posting, 2200) + fact_tokens + voice + 1500, 1500)
    add('cover_repair', cover, min(posting, 2200) + 1500, 140, 2)
    add('cover_check', config.get('CAREER_CHECK_MODEL') or HAIKU, min(posting, 2200) + 2800, 1800, 2)
    add('cover_recheck', checker, min(posting, 2200) + 1400, 800, 2)
    return stages


def forecast(stages, config, targets, profile, n, posting_chars=10000, *, board_count=None):
    facts = qualifications(profile.get('facts', []))
    fact_tokens = ceil(len(json.dumps(facts)) / 3)
    posting_tokens = ceil(posting_chars / 3)
    def model_cost(model, input_tokens, output_tokens):
        ir, out = token_rates(model, float(config['CAREER_INPUT_USD_PER_MTOK']),
                              float(config['CAREER_OUTPUT_USD_PER_MTOK']), input_tokens)
        return (input_tokens * ir + output_tokens * out) / 1e6

    estimate = {}
    if 'ingest' in stages:
        model = config['CAREER_PROFILE_IMPORT_MODEL']
        estimate['ingest'] = model_cost(model, 2500, 5000) + 2 * model_cost(model, 1500, 2000)
    level_tokens = ceil(len(json.dumps([targets.get('candidate_level', ''), targets.get('exclude_levels', [])])) / 3)
    relevance_cost = model_cost(HAIKU, 600 + posting_tokens + fact_tokens + level_tokens, 350)
    for stage in ('rejudge', 'rejudge-all'):
        if stage in stages:
            estimate[stage] = n * relevance_cost
    if 'finder' in stages:
        q = len(targets['roles']) * len(targets['locations'])
        boards = board_count if board_count is not None else sum(map(len, targets['boards'].values()))
        estimate['finder'] = q * (BASIC_CREDIT_USD + model_cost(config.get('CAREER_FINDER_MODEL') or HAIKU, 4000, 1400))
        estimate['finder'] += (5*q + 5*boards) * relevance_cost
    if 'tailor' in stages:
        estimate['tailor'] = n * sum(s['usd'] for s in application_forecast(config, profile, posting_chars).values())
    if 'compare' in stages:
        # Original, tailored resume and letter, plus one description-only extraction on a cold cache.
        estimate['compare'] = n * (model_cost(HAIKU, 3500, 900) + 3 * model_cost(HAIKU, 8000, 1800))
    if 'gap' in stages:
        estimate['gap'] = n * (model_cost(HAIKU, 700 + posting_tokens, 900) +
                               model_cost(HAIKU, 2000 + fact_tokens*2, 1500))
    return estimate


def preflight(store, state, remaining_stages, config, profile, n, selected):
    if selected is not None:
        n = len(selected)
    length = max((len(j['description']) for j in selected or []), default=10000)
    board_count = len(board_plan(store, SCOPE, state['targets'])) if 'finder' in remaining_stages else None
    estimate = forecast(remaining_stages, config, state['targets'], profile, n, length, board_count=board_count)
    usage = store.usage(SCOPE)
    remaining = state['cap_usd'] - usage['actual'] - usage['held']
    projected = sum(estimate.values())
    row = dict(stages=estimate, projected_usd=projected, remaining_usd=remaining, postings=n)
    state.setdefault('forecasts', []).append(row)
    store.event(SCOPE, 'benchmark', 'spend_forecast', row)
    print(f'Projected spend for remaining paid stages ${projected:.4f}. Remaining allowance ${remaining:.4f}.', flush=True)
    if projected > remaining:
        raise BudgetStop('Projected spend exceeds the remaining allowance. No call was sent for this stage.')

"""Inspectable configuration, with actual per-run overrides captured in traces."""
import hashlib
from pathlib import Path
from .config import CLI_SETUP, PROVIDER_MODELS, settings

ROOT = Path(__file__).resolve().parents[3]
MODEL_KEYS = {'opportunity':'CAREER_OPPORTUNITY_MODEL', 'writing':'CAREER_WRITING_MODEL',
              'applying':'CAREER_APPLICATION_MODEL', 'company':'CAREER_OPPORTUNITY_MODEL',
              'recruiter':'CAREER_OPPORTUNITY_MODEL'}


def contract(agent, *, max_results=5, base_edit=True, max_turns=None, model=None):
    config = settings()
    model_key = MODEL_KEYS.get(agent, 'CAREER_OPPORTUNITY_MODEL')
    judgment_model = config.get('CAREER_JUDGMENT_MODEL') or config.get('CAREER_OPPORTUNITY_MODEL')
    provider = config.get('CAREER_MODEL_PROVIDER')
    if provider in PROVIDER_MODELS:
        model = judgment_model = config[PROVIDER_MODELS[provider]]
    elif provider in CLI_SETUP:
        model = judgment_model = CLI_SETUP[provider][0]
    prompt = f'agents/{agent}/system.md'
    limits, tools = {}, []
    if agent == 'opportunity':
        from .harness import MAX_TURNS, MAX_SEARCHES, MAX_READS, VERSION
        from math import ceil
        extra = max(0, ceil(max_results / 5) - 1)
        limits = {'model_turns': MAX_TURNS + 4*extra, 'search_calls': MAX_SEARCHES + extra, 'read_batches': MAX_READS + extra}
        tools = ['search_jobs','read_postings','retrieve_memory','load_skill','retain_memory','submit_jobs']
        version = VERSION
    elif agent == 'writing':
        prompt = 'agents/writing/base-letter-system.md' if base_edit else 'agents/writing/tailoring-system.md'
        limits = {'model_calls': 2 if base_edit else 3, 'search_calls': 0, 'resume_changes': not base_edit}
        tools = ['submit_documents']
        version = 'base-letter-single-pass' if base_edit else 'tailored-materials'
    elif agent == 'applying':
        limits = {'model_turns': max_turns or 12, 'browser_workers': 1, 'submission': 'executor requires persisted per-application human approval'}
        tools = ['inspect_application','fill_fields','resolve_answers','attach_materials','advance_step','report_blocker']
        version = 'application-review-v4'
    else:
        limits = {'model_turns':6, 'search_calls':2, 'read_batches':2, 'memory_writes':2}
        tools = ['search_sources','read_sources','retrieve_memory','load_skill','retain_memory','submit_research']
        version = 'scoped-research-v2'
    text = (ROOT/prompt).read_text(encoding='utf-8') if (ROOT/prompt).exists() else ''
    return {'agent':agent,'version':version,'model_key':model_key,
        'model':model or config.get(model_key) or config.get('CAREER_OPPORTUNITY_MODEL') or 'Not configured',
        'prompt_path':prompt,'prompt_sha256':hashlib.sha256(text.encode()).hexdigest(),
        'tools':tools,'limits':limits,'memory_scope':agent,'shared_memory':'candidate facts with provenance',
        'configuration_kind':'current_default', 'max_results':max_results if agent=='opportunity' else None,
        'judgment_model':judgment_model if agent=='applying' else None}


def record_contract(store, scope, run_id, agent, **overrides):
    result = contract(agent, **overrides)
    result['configuration_kind'] = 'run_snapshot'
    store.event(scope, run_id, 'harness_configuration', result)
    return result

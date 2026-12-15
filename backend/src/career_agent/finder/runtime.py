"""Shared CLI and worker execution, including the isolated offline workspace."""
from ..config import CLI_SETUP, readiness, settings
from ..providers import create_provider
from ..store import Store
from .graph import Finder
from .seed_boards import known_boards
from .profile import NO_PROFILE, profile_summary
from .sources import DOMAINS, link_ok, live_index, source_registry

DEMO_SCOPE = 'finder-demo'


def demo_store(root):
    return Store(root / DEMO_SCOPE)


def live_status(enabled_routes):
    config = settings()
    state = readiness(config, require_search=False, model_key='CAREER_FINDER_MODEL')
    enabled = config['CAREER_ALLOW_LIVE'] == '1'
    missing = list(state['missing']) if enabled and DOMAINS.keys() & enabled_routes else []
    if enabled and DOMAINS.keys() & enabled_routes:
        if state['search_provider'] != 'tavily':
            missing.append('Greenhouse and Ashby discovery require CAREER_SEARCH_PROVIDER=tavily')
        if config['CAREER_MODEL_PROVIDER'] in CLI_SETUP and state['search_provider'] == 'tavily':
            state = readiness(config, model_key='CAREER_FINDER_MODEL')
            missing = list(state['missing'])
        elif not state['search_key_present']:
            missing.append('Greenhouse and Ashby discovery require a Tavily API key')
    return {'live_enabled': enabled, 'ready': enabled and not missing,
            'run_cap_usd': state['run_cap'], 'message': ', '.join(missing)}


def require_live(enabled_routes):
    state = live_status(enabled_routes)
    if not state['ready']:
        raise ValueError('Live calls are disabled: ' + (state['message'] or 'server configured for offline use'))


def require_profile(store, scope):
    facts = profile_summary(store, scope)['facts']
    if not facts:
        raise ValueError(NO_PROFILE)
    return facts


def run_live(store, scope, run_id, criteria, *, check_links=False):
    require_live(criteria.enabled_routes)
    facts = require_profile(store, scope)
    provider = None
    if DOMAINS.keys() & criteria.enabled_routes:
        provider = create_provider(store, scope, run_id, search_required=False, model_key='CAREER_FINDER_MODEL')
    sources = source_registry(live_index(provider, store, scope, run_id),
                              history=lambda: known_boards(store, scope))
    return Finder(store, scope, run_id, criteria, provider, sources,
                  check_link=link_ok if check_links else None, facts=facts).run()


def run_finder(store, scope, run_id, criteria, *, dry_run, check_links=False):
    if not dry_run:
        return run_live(store, scope, run_id, criteria, check_links=check_links)
    from .demo import Demo
    demo = Demo(criteria)
    return Finder(store, scope, run_id, criteria, demo, demo.sources()).run()

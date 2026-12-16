"""Shared CLI and worker execution, including the isolated offline workspace."""
from ..config import readiness, settings
from ..store import Store
from .graph import Finder
from .seed_boards import known_boards
from .profile import NO_PROFILE, profile_summary
from .sources import source_registry
from .probe import is_live

DEMO_SCOPE = 'finder-demo'


def demo_store(root):
    return Store(root / DEMO_SCOPE)


def live_status():
    config = settings()
    state = readiness(config, model_key='CAREER_FINDER_MODEL')
    enabled = config['CAREER_ALLOW_LIVE'] == '1'
    return {'live_enabled': enabled, 'ready': enabled, 'run_cap_usd': state['run_cap'], 'message': ''}


def require_live():
    state = live_status()
    if not state['ready']:
        raise ValueError('Live calls are disabled: ' + (state['message'] or 'server configured for offline use'))


def require_profile(store, scope):
    facts = profile_summary(store, scope)['facts']
    if not facts:
        raise ValueError(NO_PROFILE)
    return facts


def run_live(store, scope, run_id, criteria):
    require_live()
    facts = require_profile(store, scope)
    sources = source_registry(history=lambda: known_boards(store, scope))
    if 'linkedin_guest_search' in sources:
        sources['linkedin_guest_search'].disabled_reason = 'LinkedIn guest searches are disabled.'
    return Finder(store, scope, run_id, criteria, sources, verify=is_live, facts=facts).run()


def run_finder(store, scope, run_id, criteria, *, dry_run):
    if not dry_run:
        return run_live(store, scope, run_id, criteria)
    from .demo import Demo
    demo = Demo(criteria)
    return Finder(store, scope, run_id, criteria, demo.sources()).run()

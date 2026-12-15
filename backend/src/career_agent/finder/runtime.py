"""Shared CLI and worker execution, including the isolated offline workspace."""
from ..config import readiness, settings
from ..store import Store
from .graph import Finder
from .seed_boards import known_boards
from .profile import NO_PROFILE, profile_summary
from .sources import link_ok, source_registry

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


def run_live(store, scope, run_id, criteria, *, check_links=False):
    require_live()
    facts = require_profile(store, scope)
    sources = source_registry(history=lambda: known_boards(store, scope))
    return Finder(store, scope, run_id, criteria, sources,
                  check_link=link_ok if check_links else None, facts=facts).run()


def run_finder(store, scope, run_id, criteria, *, dry_run, check_links=False):
    if not dry_run:
        return run_live(store, scope, run_id, criteria, check_links=check_links)
    from .demo import Demo
    demo = Demo(criteria)
    return Finder(store, scope, run_id, criteria, demo.sources()).run()

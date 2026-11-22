"""Shared CLI and worker execution, including the isolated offline workspace."""
from ..config import readiness, settings
from ..providers import AnthropicProvider
from ..store import Store
from .demo import Demo
from .graph import Finder
from .sources import link_ok, live_index, source_registry

DEMO_SCOPE = 'finder-demo'


def demo_store(root):
    return Store(root / DEMO_SCOPE)


def require_live():
    state = readiness(settings(), model_key='CAREER_FINDER_MODEL')
    if not state['ready']:
        raise ValueError('Live calls are disabled: ' + ', '.join(state['missing']))
    if state['search_provider'] != 'tavily' or not state['search_key_present']:
        raise ValueError('Finder site searches require CAREER_SEARCH_PROVIDER=tavily and a configured Tavily key')


def run_finder(store, scope, run_id, criteria, *, dry_run, check_links=False):
    if dry_run:
        provider = Demo(criteria)
        sources = provider.sources()
        check = None
    else:
        require_live()
        provider = AnthropicProvider(store, scope, run_id, model_key='CAREER_FINDER_MODEL')
        sources = source_registry(live_index(provider, store, scope, run_id))
        check = link_ok if check_links else None
    return Finder(store, scope, run_id, criteria, provider, sources, check_link=check).run()

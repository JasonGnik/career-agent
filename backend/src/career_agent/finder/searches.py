from fastapi import HTTPException

from ..store import ident

DEFAULT_SEARCH = 'default'
DEFAULT_SEARCH_NAME = 'Default search'
SEARCH_KIND = 'finder_search'


def setting_key(key, search_id):
    return key if search_id == DEFAULT_SEARCH else f'{key}:{search_id}'


def searches(store, scope):
    saved = store.all(scope, SEARCH_KIND)
    default = next((row['name'] for row in saved if row['id'] == DEFAULT_SEARCH), DEFAULT_SEARCH_NAME)
    return [{'id': DEFAULT_SEARCH, 'name': default}, *(
        {'id': row['id'], 'name': row['name']} for row in reversed(saved) if row['id'] != DEFAULT_SEARCH)]


def require_search(store, scope, search_id):
    if search_id != DEFAULT_SEARCH and not store.get(scope, SEARCH_KIND, search_id):
        raise HTTPException(404, 'Saved search not found.')
    return search_id


def save_search(store, scope, name, search_id=None):
    if search_id is not None:
        require_search(store, scope, search_id)
    return store.put(scope, SEARCH_KIND, search_id or ident(), {'name': name})


def job_search_id(db, scope, job_id):
    row = db.execute('SELECT search_id FROM finder_jobs WHERE scope=? AND id=?', (scope, job_id)).fetchone()
    return row['search_id'] if row else DEFAULT_SEARCH

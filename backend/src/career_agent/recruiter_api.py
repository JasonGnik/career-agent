from datetime import UTC, datetime
import os

from fastapi import APIRouter, HTTPException
from pydantic import StrictBool

from .models import StrictModel
from .monid_connection import monid_connected
from .monid_people import SEARCH
from .recruiter_lookup import KIND, SEND_LIMITS, list_lookups, lookup_preferences


class RecruiterPreferences(StrictModel):
    enabled: StrictBool
    shared_background: StrictBool = False
    verify_work_email: StrictBool = False


def recruiter_router(store, scope):
    router = APIRouter(prefix='/recruiters')

    @router.get('')
    def list_for_review():
        return list_lookups(store, scope)

    @router.get('/preferences')
    def preferences():
        values = lookup_preferences(store, scope)
        connected = monid_connected(store.app_path.parent)
        quota = store.get(scope, 'monid_quota', datetime.now(UTC).date().isoformat()) or {}
        return {'enabled': connected and values.get('enabled', False), 'connected': connected,
                'shared_background': values.get('shared_background', False),
                'verify_work_email': values.get('verify_work_email', False),
                'searches_used': len(quota.get(SEARCH, [])), 'search_limit': SEND_LIMITS[SEARCH],
                'available': os.getenv('CAREER_ISOLATED_PROFILE') != '1'}

    @router.put('/preferences')
    def save_preferences(body: RecruiterPreferences):
        if os.getenv('CAREER_ISOLATED_PROFILE') == '1':
            raise HTTPException(409, 'Recruiter lookups are available in the local workspace.')
        if body.enabled and not monid_connected(store.app_path.parent):
            raise HTTPException(409, 'Connect Monid in Settings or set MONID_API_KEY before enabling outreach.')
        store.put(scope, 'settings', KIND, body.model_dump())
        return preferences()

    return router

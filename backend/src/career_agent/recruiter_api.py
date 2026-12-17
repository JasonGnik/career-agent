import os

from fastapi import APIRouter, HTTPException
from pydantic import StrictBool

from .models import StrictModel
from .recruiter_lookup import JOBS_PER_DAY, KIND, list_lookups, lookup_preferences


class RecruiterPreferences(StrictModel):
    enabled: StrictBool
    shared_background: StrictBool


def recruiter_router(store, scope):
    router = APIRouter(prefix='/recruiters')

    @router.get('')
    def list_for_review():
        return list_lookups(store, scope)

    @router.get('/preferences')
    def preferences():
        values = lookup_preferences(store, scope)
        return {'enabled': values.get('enabled', False), 'shared_background': values.get('shared_background', False),
                'job_limit': JOBS_PER_DAY, 'available': os.getenv('CAREER_ISOLATED_PROFILE') != '1'}

    @router.put('/preferences')
    def save_preferences(body: RecruiterPreferences):
        if os.getenv('CAREER_ISOLATED_PROFILE') == '1':
            raise HTTPException(409, 'Recruiter lookups are available in the local workspace.')
        store.put(scope, 'settings', KIND, body.model_dump())
        return preferences()

    return router

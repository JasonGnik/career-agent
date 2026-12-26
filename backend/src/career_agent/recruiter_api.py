from datetime import UTC, datetime
from typing import Literal
import re

from fastapi import APIRouter, HTTPException
from pydantic import Field, StrictBool

from .models import StrictModel
from .monid_connection import monid_available, monid_connected
from .monid_people import SEARCH
from .recruiter_identity import identity
from .recruiter_lookup import (KIND, SEND_LIMITS, confirmed_contact, enqueue, list_lookups,
                               lookup_preferences, lookup_view, outreach, update_outreach)


class RecruiterRequest(StrictModel):
    enabled: StrictBool
    company_url: str = Field(default='', max_length=512)


class RecruiterPreferences(StrictModel):
    enabled: StrictBool
    shared_background: StrictBool = False
    verify_work_email: StrictBool = False


class DraftRequest(StrictModel):
    linkedin_url: str = Field(min_length=1, max_length=512)
    intent: Literal['recruiter', 'manager', 'connection', 'referral', 'follow-up', 'thank-you', 'contact follow-up']


class ContactStatusRequest(StrictModel):
    linkedin_url: str = Field(min_length=1, max_length=512)
    status: Literal['sent', 'followed-up', 'replied']


def recruiter_router(store, scope):
    router = APIRouter(prefix='/recruiters')

    @router.get('')
    def list_for_review():
        return list_lookups(store, scope)

    @router.post('/{job_id}/draft')
    def draft_for_intent(job_id: str, body: DraftRequest):
        pair = confirmed_contact(store, scope, job_id, body.linkedin_url)
        if not pair:
            raise HTTPException(404, 'Confirmed contact unavailable.')
        return {'draft': outreach(*pair, body.intent)}

    @router.post('/{job_id}/contact-status')
    def update_contact_status(job_id: str, body: ContactStatusRequest):
        if not confirmed_contact(store, scope, job_id, body.linkedin_url):
            raise HTTPException(404, 'Confirmed contact unavailable.')
        return update_outreach(store, scope, job_id, body.linkedin_url, body.status)

    @router.get('/preferences')
    def preferences():
        values = lookup_preferences(store, scope)
        connected = monid_connected(store.app_path.parent)
        quota = store.get(scope, 'monid_quota', datetime.now(UTC).date().isoformat()) or {}
        return {'enabled': False, 'connected': connected,
                'shared_background': values.get('shared_background', False),
                'verify_work_email': values.get('verify_work_email', False),
                'searches_used': len(quota.get(SEARCH, [])), 'search_limit': SEND_LIMITS[SEARCH],
                'available': monid_available()}

    @router.put('/preferences')
    def save_preferences(body: RecruiterPreferences):
        if not monid_available():
            raise HTTPException(409, 'Recruiter lookups are available in the local workspace.')
        if body.enabled and not monid_connected(store.app_path.parent):
            raise HTTPException(409, 'Connect Monid in Settings or set MONID_API_KEY before enabling outreach.')
        store.put(scope, 'settings', KIND, body.model_dump(exclude={'enabled'}))
        return preferences()

    @router.post('/{application_id}')
    def find(application_id: str, body: RecruiterRequest):
        if not monid_available():
            raise HTTPException(409, 'Recruiter lookups are available in the local workspace.')
        if body.enabled and not monid_connected(store.app_path.parent):
            raise HTTPException(409, 'Connect Monid in Settings to find a recruiter.')
        match = re.fullmatch(r'finder-(\d+)', application_id)
        key = match[1] if match else 'application:' + application_id
        if not body.enabled:
            enqueue(store, scope, key, {}, enabled=False)
            if result := lookup_view(store, scope, key):
                return result
        record = store.get(scope, 'apply_card', application_id) or store.get(scope, 'application', application_id)
        if not record or not record.get('job'):
            raise HTTPException(404, 'This job is no longer available.')
        job = record['job']
        if not body.enabled:
            return {'job_id': key, 'enabled': False, 'status': 'paused', 'contacts': [], 'shared_background': [],
                    'company': job.get('company'), 'job_title': job.get('title')}
        if body.company_url and not identity(body.company_url):
            raise HTTPException(422, 'Use the employer’s website or LinkedIn company page from the posting.')
        enqueue(store, scope, key, job, company_url=body.company_url)
        result = lookup_view(store, scope, key)
        if not result:
            raise HTTPException(409, 'We couldn’t identify the employer on this posting.')
        return result

    return router

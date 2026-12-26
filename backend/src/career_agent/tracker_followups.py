"""Local next actions for submitted applications."""
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
from pydantic import Field

from .models import StrictModel
from .store import now

KIND = 'tracker_followup'


def local_zone(store, scope):
    return ZoneInfo(store.preferences(scope).get('timezone', 'America/Chicago'))


def business_days_after(day, count=5):
    while count:
        day += timedelta(days=1)
        if day.weekday() < 5:
            count -= 1
    return day.isoformat()


def active(app):
    return app and app.get('status') in ('submitted', 'applied', 'interview')


def next_actions(store, scope, applications):
    records = {row['id']: row for row in store.all(scope, KIND)}
    zone = local_zone(store, scope)
    today = datetime.now(zone).date().isoformat()
    result = []
    for app in applications:
        if not active(app):
            continue
        saved = records.get(app['id'], {})
        start = app.get('submitted_at') or app['created_at']
        if app['status'] == 'interview':
            start = next((event['occurred_at'] for event in reversed(app['events'])
                          if event.get('status') == 'interview' and event.get('occurred_at')), start)
        due = saved.get('due_date') or business_days_after(datetime.fromisoformat(start).astimezone(zone).date())
        result.append({'application_id': app['id'], 'company': app['job']['company'], 'role': app['job']['title'],
                       'status': app['status'], 'next_action': saved.get('next_action', 'Send follow-up'),
                       'due_date': due, 'sent_at': saved.get('sent_at'), 'due': due <= today})
    return sorted(result, key=lambda item: item['due_date'])


class FollowupRequest(StrictModel):
    next_action: Literal['Send follow-up', 'Wait for response', 'Check application status']
    due_date: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')


def followup_router(store, scope):
    router = APIRouter(prefix='/tracker/follow-ups')

    def today(application_id):
        if not active(store.get(scope, 'application', application_id)):
            raise HTTPException(404, 'Active application unavailable.')
        return datetime.now(local_zone(store, scope)).date()

    @router.put('/{application_id}')
    def save_followup(application_id: str, body: FollowupRequest):
        current = today(application_id)
        try:
            due = date.fromisoformat(body.due_date)
        except ValueError:
            raise HTTPException(422, 'Choose a valid follow-up date.') from None
        if due < current:
            raise HTTPException(422, 'Choose today or a future follow-up date.')
        previous = store.get(scope, KIND, application_id) or {}
        saved = {**body.model_dump(), 'sent_at': previous.get('sent_at')}
        store.put(scope, KIND, application_id, saved)
        return {**saved, 'due': due <= current}

    @router.post('/{application_id}/sent')
    def mark_followup_sent(application_id: str):
        saved = {'next_action': 'Wait for response', 'due_date': business_days_after(today(application_id)),
                 'sent_at': now()}
        store.put(scope, KIND, application_id, saved)
        return {**saved, 'due': False}

    return router

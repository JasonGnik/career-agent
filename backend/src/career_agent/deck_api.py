from typing import Literal

from fastapi import APIRouter, File, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import Field

from .apply_deck import KIND, app_id, attachment, deck, decide, enqueue_prep, saved_ids
from .deck_intake import intake, manual_materials, private_apply_path, save_intake
from .models import StrictModel
from .applications import tracker_summary


class Decision(StrictModel):
    action: Literal['accept','reject','save']
    version: int
    edits: dict[str, str | list[str] | None] = Field(default_factory=dict)
    letter: str | None = Field(default=None, max_length=12000)
    anyway: bool = False
    live: bool = False
    remember: bool = True
    note: str = Field(default='', max_length=2000)


class IntakeEdit(StrictModel):
    id: str = Field(max_length=1000)
    value: str = Field(max_length=12000)


def deck_router(store, scope):
    router = APIRouter(prefix='/apply-deck')

    @router.get('')
    def snapshot():
        return deck(store, scope)

    @router.get('/intake')
    def read_intake(response: Response):
        response.headers['Cache-Control'] = 'no-store'
        return intake(store, scope)

    @router.post('/intake')
    def edit_intake(body: IntakeEdit):
        try:
            return save_intake(store, scope, body.id, body.value)
        except ValueError as exc:
            # Validation errors can include the raw profile. Return only explicit field feedback.
            detail = str(exc) if type(exc) is ValueError else 'Check the answer format or length.'
            raise HTTPException(422, detail) from exc

    @router.get('/{job_id}/manual-materials')
    def materials(job_id: int, response: Response):
        card = store.get(scope, KIND, app_id(job_id))
        if not card:
            raise HTTPException(404, 'Apply card not found.')
        response.headers['Cache-Control'] = 'no-store'
        return manual_materials(store, scope, card)

    @router.get('/manual-materials')
    def application_materials(application_id: str, response: Response):
        application = store.get(scope, 'application', application_id)
        if not application:
            raise HTTPException(404, 'Application not found.')
        response.headers['Cache-Control'] = 'no-store'
        return manual_materials(store, scope, {'job': application.get('job') or {}})

    @router.get('/activity')
    def activity():
        return tracker_summary(store, scope)

    @router.post('/prepare', status_code=202)
    def batch():
        ids = saved_ids(store, scope, include_new=True)
        queued = 0
        for job_id in ids:
            try:
                enqueue_prep(store, scope, job_id, from_finder=True, from_review=True)
                queued += 1
            except ValueError:
                # A concurrent Finder decision can make a job inactive.
                continue
        return {'queued': queued}

    @router.post('/{job_id}/decision')
    def decision(job_id: int, body: Decision):
        try:
            card = decide(store, scope, job_id, allow_workday=False, **body.model_dump())
            return {'status': card['status']}
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post('/{job_id}/retry', status_code=202)
    def retry(job_id: int):
        card = store.get(scope, KIND, app_id(job_id))
        if not card or card['status'] != 'needs_manual' or card.get('accepted_at'):
            raise HTTPException(409, 'Only interrupted or failed preparations can be retried.')
        try:
            card = enqueue_prep(store, scope, job_id, offline=card.get('offline', False), from_review=True)
            return {'status': card['status']}
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post('/{job_id}/attachment')
    def upload(job_id: int, field: str, file: UploadFile = File()):
        card = store.get(scope, KIND, app_id(job_id))
        if not card or card['status'] not in ('ready','needs_you') or not any(
                f['id'] == field and f['type'] == 'file' for f in card['form']['fields']):
            raise HTTPException(409, 'File field unavailable.')
        try:
            return {'token': attachment(store, job_id, field, file.file.read(5_000_001))}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get('/{job_id}/screenshot')
    def screenshot(job_id: int):
        card = store.get(scope, KIND, app_id(job_id))
        if not card or not card.get('screenshot'):
            raise HTTPException(404, 'Screenshot unavailable.')
        try:
            path = private_apply_path(store, 'apply-screenshots', app_id(job_id) + '.png')
        except ValueError:
            raise HTTPException(404, 'Screenshot unavailable.') from None
        if not path.is_file():
            raise HTTPException(404, 'Screenshot unavailable.')
        return FileResponse(path,
                            media_type='image/png', headers={'Cache-Control':'no-store'})
    return router

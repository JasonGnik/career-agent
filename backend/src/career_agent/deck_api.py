from functools import lru_cache
from threading import Lock
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, File, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import Field

from .apply_deck import (KIND, app_id, attachment, decide, enqueue_prep,
                         legacy_workday_draft, queue_found_jobs, save_weekly_target)
from .finder.queue import refill
from .deck_views import summary
from .deck_freshness import check_queue
from .company_intake import draft_companies, is_company_prompt
from .deck_facts import FactError, missing_facts, open_fields, save_fact
from .intake import confirm_jobs, ranked, repeated_confirmations, save_entries
from .deck_intake import intake, manual_materials, private_apply_path, save_intake
from .letter_import import import_letter
from .models import StrictModel
from .profile_import import MAX_FILE_BYTES, read_document
from .provider_retry import draft
from .applications import LetterVoice, get_application_profile, letter_tone, save_letter_settings, tracker_summary


class WeeklyTarget(StrictModel):
    limit: int = Field(strict=True, gt=0)
    revision: int = Field(default=0, strict=True, ge=0)


class Decision(StrictModel):
    action: Literal['accept','reject','save','later']
    version: int
    edits: dict[str, str | list[str] | None] = Field(default_factory=dict)
    letter: str | None = Field(default=None, max_length=12000)
    anyway: bool = False
    live: bool = False
    remember: bool = False
    confirmed_fields: list[str] = Field(default_factory=list)
    reviewed_answers: dict[str, str | list[str] | None] | None = None
    reviewed_snapshot: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')
    note: str = Field(default='', max_length=2000)


class FactAnswer(StrictModel):
    finder_id: int
    version: int
    field_id: str = Field(min_length=1, max_length=1000)
    raw_thoughts: str | None = Field(default=None, max_length=4000)
    choice: str | None = Field(default=None, max_length=4000)


class Entry(StrictModel):
    token: str = Field(min_length=1, max_length=16000, pattern=r'^[0-9a-f]{64}:[0-9]{1,12}(,[0-9]{1,12})*$')
    value: str = Field(min_length=1, max_length=4000, pattern=r'\S')


class InterviewAnswers(StrictModel):
    entries: list[Entry] = Field(min_length=1, max_length=6)


class IntakeEdit(StrictModel):
    id: str = Field(max_length=1000)
    value: str = Field(max_length=12000)


class LetterSettings(StrictModel):
    cover_letters: bool = Field(strict=True)
    cover_letter_voice: LetterVoice


def deck_router(store, scope, views):
    router = APIRouter(prefix='/apply-deck')

    @router.get('')
    def snapshot():
        return summary(views.read())

    @router.put('/weekly-target')
    def set_weekly_target(body: WeeklyTarget):
        saved = save_weekly_target(store, scope, **body.model_dump(exclude_unset=True))
        if saved is None:
            raise HTTPException(409, 'Weekly target changed. Reopen the editor and try again.')
        return saved if 'revision' in body.model_fields_set else {'limit': saved['limit']}

    @router.get('/version')
    def version():
        return {'version': views.version()}

    @router.get('/{job_id}/detail')
    def detail(job_id: int):
        for card in views.read()['cards']:
            if card['finder_id'] == job_id:
                return card
        raise HTTPException(404, 'Apply card not found.')

    interview_lock = Lock()

    @lru_cache(maxsize=1)
    def interview_for_revision(revision):
        personal = []
        rows = list(open_fields(store, scope, confirmations=personal))
        result = {'facts': ranked(rows)}
        repeated = [q for q, _ in repeated_confirmations(personal)]
        if repeated:
            result['repeated_confirmations'] = sorted(repeated, key=lambda q: -q['cards'])
        if any(r.field.required and is_company_prompt(r.field, r.card['job']['company']) for r in rows):
            result['company_drafts_pending'] = True
        return result

    @router.get('/missing-facts')
    def outstanding(finder_id: int | None = None):
        if finder_id is not None:
            return {'facts': missing_facts(store, scope, finder_id)}
        with interview_lock:
            return interview_for_revision(views.version())

    @router.post('/repeated-confirmations')
    def confirm(body: Entry):
        try:
            return confirm_jobs(store, scope, body.token, body.value)
        except FactError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post('/company-drafts')
    def company_drafts():
        return draft_companies(store, scope)

    @router.post('/missing-facts')
    def answer(body: FactAnswer | InterviewAnswers):
        try:
            if isinstance(body, InterviewAnswers):
                return save_entries(store, scope, **body.model_dump())
            return save_fact(store, scope, **body.model_dump())
        except FactError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.get('/intake')
    def read_intake(response: Response):
        response.headers['Cache-Control'] = 'no-store'
        return intake(store, scope)

    @router.get('/cover-letters')
    def read_letters():
        profile = get_application_profile(store, scope)
        return LetterSettings(cover_letters=profile['cover_letters'] is not False,
                              cover_letter_voice=letter_tone(profile['cover_letter_voice']))

    @router.put('/cover-letters')
    def edit_letters(body: LetterSettings):
        save_letter_settings(store, scope, body.model_dump())
        return body

    @router.post('/cover-letters/import')
    def propose_template(file: UploadFile, response: Response, detect: bool = False):
        response.headers['Cache-Control'] = 'no-store'
        try:
            filename = file.filename or ''
            source = read_document(file.file.read(MAX_FILE_BYTES + 1), filename,
                                   'cover_letter', preserve_layout=True)
        except ValueError:
            raise HTTPException(422, 'Choose a readable PDF, DOCX, TXT or Markdown letter up to 5 MB.') from None
        source = source.replace('\r\n', '\n').replace('\r', '\n')
        if filename.lower().endswith('.pdf'):
            source = source.rstrip('\n')
        if len(source) > 12000:
            raise HTTPException(422, 'Shorten the letter to 12,000 characters or fewer.')
        return import_letter(store, scope, source, detect)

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

    def replace_missing(tasks):
        if store.get(scope, 'settings', 'finder_pool') and not refill(store, scope):
            tasks.add_task(queue_found_jobs, store, scope)

    @router.post('/freshness')
    def freshness(tasks: BackgroundTasks, finder_id: int | None = None):
        result = check_queue(store, scope, finder_id)
        if result['counts'].get('closed'):
            replace_missing(tasks)
        return result

    @router.post('/prepare', status_code=202)
    def batch():
        return {'queued': len(queue_found_jobs(store, scope)['picked'])}

    @router.post('/{job_id}/draft-answers')
    def draft_answers(job_id: int):
        return draft(store, scope, job_id)

    @router.post('/{job_id}/decision')
    def decision(job_id: int, body: Decision, tasks: BackgroundTasks):
        try:
            card = decide(store, scope, job_id, **body.model_dump(exclude={'remember'}))
            if body.action == 'reject':
                replace_missing(tasks)
            return {'status': card['status']}
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post('/{job_id}/retry', status_code=202)
    def retry(job_id: int):
        card = store.get(scope, KIND, app_id(job_id))
        if not card or not (legacy_workday_draft(card) or card['status'] == 'needs_manual' and not card.get('accepted_at')):
            raise HTTPException(409, 'Only interrupted or failed preparations can be retried.')
        try:
            card = enqueue_prep(store, scope, job_id, offline=card.get('offline', False), from_review=True)
            return {'status': card['status']}
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post('/{job_id}/attachment')
    def upload(job_id: int, field: str, file: UploadFile = File()):
        card = store.get(scope, KIND, app_id(job_id))
        if not card or card['status'] not in ('ready','needs_you','awaiting_answer') or not any(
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

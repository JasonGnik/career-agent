from datetime import datetime
from functools import lru_cache
from threading import Lock
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, File, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import Field

from .finder.pool import active_ids
from .apply_deck import (KIND, answer_handoff, app_id, attachment, attachment_formats, decide, undo_skip,
                         enqueue_prep, queue_found_jobs)
from .review_capacity import save_weekly_target
from .finder.queue import refill
from .finder.card_extract import enrich_card
from .finder.searches import DEFAULT_SEARCH, job_search_id, require_search, searches, setting_key
from .deck_views import summary
from .deck_freshness import check_queue
from .company_intake import draft_companies, is_company_prompt
from .deck_facts import FactError, draft_from_notes, missing_facts, open_fields, save_fact
from .intake import confirm_jobs, ranked, repeated_confirmations, save_entries
from .deck_intake import intake, manual_materials, private_apply_path, save_intake
from .letter_import import import_letter
from .letter_policy import LetterChoice, get_policy, save_choice
from .models import StrictModel
from .profile_import import MAX_FILE_BYTES, read_document
from .provider_retry import draft
from .applications import LetterVoice, get_application_profile, letter_tone, save_letter_settings, tracker_summary


class WeeklyTarget(StrictModel):
    limit: int = Field(strict=True, gt=0)
    revision: int = Field(default=0, strict=True, ge=0)


class Handoff(StrictModel):
    id: str = Field(pattern=r'^[a-f0-9]{32}$')
    value: str = ''


class Decision(StrictModel):
    action: Literal['accept','reject','save','later']
    version: int
    edits: dict[str, str | list[str] | None] = Field(default_factory=dict)
    letter: str | None = Field(default=None, max_length=12000)
    anyway: bool = False
    live: bool = False
    remember: bool = False
    reviewed_answers: dict[str, str | list[str] | None] | None = None
    reviewed_snapshot: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')
    note: str = Field(default='', max_length=2000)


class AnswerField(StrictModel):
    version: int
    field_id: str = Field(min_length=1, max_length=1000)


class AnswerNotes(AnswerField):
    notes: str = Field(max_length=4000, pattern=r'\S')


class FactAnswer(AnswerField):
    finder_id: int
    raw_thoughts: str | None = Field(default=None, max_length=4000)
    edited_answer: str | None = Field(default=None, max_length=4000)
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

    def card_search(job_id):
        with store.db() as db:
            return job_search_id(db, scope, job_id)

    @router.get('')
    def snapshot(search_id: str | None = None, card: int | None = None, all_searches: bool = False):
        selected = require_search(store, scope, search_id) if search_id is not None else (
            card_search(card) if card is not None else DEFAULT_SEARCH)
        view = views.read(selected)
        if all_searches:
            view = dict(view, pipeline=[
                row for search in searches(store, scope)
                for row in views.read(search['id'])['pipeline']
            ])
        return summary(view)

    @router.put('/weekly-target')
    def set_weekly_target(body: WeeklyTarget, search_id: str = DEFAULT_SEARCH):
        selected = require_search(store, scope, search_id)
        saved = save_weekly_target(store, scope, search_id=selected, **body.model_dump(exclude_unset=True))
        if saved is None:
            raise HTTPException(409, 'Weekly target changed. Reopen the editor and try again.')
        return saved if 'revision' in body.model_fields_set else {'limit': saved['limit']}

    @router.get('/attention')
    def attention():
        day = datetime.now(ZoneInfo(store.preferences(scope)['timezone'])).date().isoformat()
        saved = searches(store, scope)
        counts = [views.read(search['id'])['counts'] for search in saved]
        waiting = sum(row.get('needs_you', 0) + row.get('awaiting_answer', 0) for row in counts)
        runs = []
        with store.db() as db:
            for row in db.execute("""SELECT id, json_extract(payload,'$.search_id') AS search_id
                    FROM runs WHERE scope=? AND status IN ('completed','partial')
                    AND json_extract(payload,'$.agent')='finder' AND json_extract(payload,'$.scheduled')=1
                    AND json_extract(payload,'$.cleared_at') IS NULL
                    AND json_extract(payload,'$.discovery_day')=?""", (scope, day)):
                pool = active_ids(db, scope, row['search_id'])
                if pool:
                    fresh = sum(job[0] in pool for job in db.execute(
                        'SELECT id FROM finder_jobs WHERE scope=? AND run_id=?', (scope, row['id'])))
                    if fresh:
                        runs.append(dict(row, matches=fresh))
        return dict(waiting=waiting, runs=runs)

    @router.get('/version')
    def version():
        return {'version': views.version()}

    @router.get('/{job_id}/detail')
    def detail(job_id: int):
        for card in views.read(card_search(job_id))['cards']:
            if card['finder_id'] == job_id:
                return card
        raise HTTPException(404, 'Apply card not found.')

    @router.post('/{job_id}/extract')
    def extract(job_id: int):
        card = detail(job_id)
        if card.get('offline') or not card['job'].get('description'):
            return {'changed': False}
        return {'changed': enrich_card(store, scope, job_id)}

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

    @router.get('/letter-policy')
    def read_letter_policy():
        return get_policy(store, scope).public()

    @router.put('/letter-policy')
    def update_letter_policy(body: LetterChoice):
        try:
            return save_choice(store, scope, body).public()
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @router.get('/letter-policy/pdf')
    def download_letter():
        try:
            content = get_policy(store, scope).pdf(store)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return Response(content, media_type='application/pdf', headers={
            'Cache-Control': 'no-store', 'Content-Disposition': 'attachment; filename="cover-letter.pdf"'})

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
        if detect and get_policy(store, scope).mode != 'legacy':
            raise HTTPException(409, 'AI swaps are off for this cover letter choice.')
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

    def replace_missing(tasks, search_id):
        if store.get(scope, 'settings', setting_key('finder_pool', search_id)) and not refill(store, scope, search_id=search_id):
            tasks.add_task(queue_found_jobs, store, scope, search_id=search_id)

    @router.post('/freshness')
    def freshness(tasks: BackgroundTasks, finder_id: int | None = None, search_id: str | None = None):
        selected = require_search(store, scope, search_id) if search_id is not None else (
            card_search(finder_id) if finder_id is not None else DEFAULT_SEARCH)
        result = check_queue(store, scope, finder_id, search_id=selected)
        if result['counts'].get('closed'):
            replace_missing(tasks, selected)
        return result

    @router.post('/prepare', status_code=202)
    def batch(search_id: str = DEFAULT_SEARCH):
        selected = require_search(store, scope, search_id)
        return {'queued': len(queue_found_jobs(store, scope, search_id=selected)['picked'])}

    @router.post('/{job_id}/draft-answers')
    def draft_answers(job_id: int):
        return draft(store, scope, job_id)

    @router.post('/{job_id}/draft-answer')
    def draft_answer(job_id: int, body: AnswerNotes):
        try:
            return draft_from_notes(store, scope, job_id, **body.model_dump())
        except FactError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post('/{job_id}/decision')
    def decision(job_id: int, body: Decision, tasks: BackgroundTasks):
        try:
            card = decide(store, scope, job_id, **body.model_dump(exclude={'remember'}))
            if body.action == 'reject':
                replace_missing(tasks, card_search(job_id))
                if card.get('before_skip'):
                    return {'status': card['status'], 'undo_version': card['version']}
            return {'status': card['status']}
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post('/{job_id}/undo-skip')
    def restore(job_id: int, version: int, search_id: str = DEFAULT_SEARCH):
        try:
            undo_skip(store, scope, job_id, version, search_id)
            return {'restored': True}
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post('/{job_id}/handoff')
    def handoff(job_id: int, body: Handoff):
        try:
            answer_handoff(store, scope, job_id, body.id, body.value.strip())
            return {'accepted': True}
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post('/{job_id}/retry', status_code=202)
    def retry(job_id: int):
        try:
            card = enqueue_prep(store, scope, job_id, from_review=True, retry=True)
            return {'status': card['status']}
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post('/{job_id}/attachment')
    def upload(job_id: int, field: str, file: UploadFile = File()):
        card = store.get(scope, KIND, app_id(job_id))
        if not card or card['status'] not in ('ready','needs_you','awaiting_answer'):
            raise HTTPException(409, 'File field unavailable.')
        form = card['form']
        target = next((f for f in form['fields'] if f['id'] == field and f['type'] == 'file'), None)
        if not target:
            raise HTTPException(409, 'File field unavailable.')
        try:
            formats = attachment_formats(form['ats'], target['label'])
            return {'token': attachment(store, job_id, field, file.file.read(5_000_001), formats=formats)}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get('/{job_id}/screenshot')
    def screenshot(job_id: int):
        card = store.get(scope, KIND, app_id(job_id))
        if not card or not card.get('screenshot'):
            raise HTTPException(404, 'Screenshot unavailable.')
        try:
            if attempt := card.get('screenshot_attempt'):
                path = private_apply_path(store, 'submission-receipts', attempt + '.png')
            else:
                path = private_apply_path(store, 'apply-screenshots', app_id(job_id) + '.png')
        except ValueError:
            raise HTTPException(404, 'Screenshot unavailable.') from None
        if not path.is_file():
            raise HTTPException(404, 'Screenshot unavailable.')
        return FileResponse(path,
                            media_type='image/png', headers={'Cache-Control':'no-store'})
    return router

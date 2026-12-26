import hashlib
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException, UploadFile, Request, Query
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse, FileResponse
from .letter_policy import LetterChoice, save_choice
from .models import Preferences, Feedback, RunRequest, QualityReview
from . import onboarding, interview_intake
from .autonomy import ApplyPolicy, read_policy, save_policy
from .deck_browser import submit_enabled
from .settings_api import settings_router
from .monid_connection import monid_connection_router
from .recruiter_api import recruiter_router
from .interview_resume import import_resume
from .receipt_api import receipt_router
from .tracker_followups import followup_router
from .deck_api import deck_router
from .deck_views import DeckViews
from .finder.api import finder_router
from .finder.queue import engine_criteria, saved_settings
from .config import readiness, settings
from .workflow_models import ResearchRequest, JourneyRequest
from .research_models import known_employer
from .registry import catalog, inspect_agent
from .costs import costs_router
from .store import Store
from .tracker_import import HistoryImport, import_history
from .tracing import redact
from .profile_facts import (MEDIA_TYPES, candidate_profile, edit_fact, import_document,
                            profile_facts, record_answer, record_onboarding_answer, refresh_imports)
from .career_interview import PROMPTS, next_questions
from .criteria import criteria_from_facts, match_criteria
from .learning import save_feedback, replay_saved_jobs
from .application_approvals import ApproveApplicationRequest, approve_application, review_queue
from .applying import submit_approved_application
from .application_browser import inspect_application_form, fill_application_form
from .applications import (ApplicationProfile, PrepareApplicationRequest, RefreshApplicationRequest,
    ApplicationEventRequest, save_application_profile, save_letter_settings, get_application_profile, prepare_application,
    refresh_application, record_application_event, list_applications, sync_gmail, tracker_summary)
from .browser_source import BrowserStop
from .campaigns import CampaignRequest, create_campaign, campaign_view, resume_campaign
from .writing_store import list_materials, save_material, material_versions, enqueue_writing, writing_inputs_changed, document_source
from .models import StrictModel
from pydantic import Field
from typing import Literal


class MaterialRequest(StrictModel):
    preferred: bool | None = None
    kind: Literal['resume', 'cover_letter', 'resume_variant', 'cover_letter_base']
    name: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=20, max_length=40000)
    role_family: str = Field(default='', max_length=200)
    base_id: str | None = None
    expected_version: int | None = Field(default=None, ge=1)


class ProfileEdit(StrictModel):
    answer: str = Field(min_length=1, max_length=4000)


class InterviewAnswer(ProfileEdit):
    question_id: str = Field(min_length=1, max_length=600)


class CriteriaMatchRequest(StrictModel):
    job_id: str | None = Field(default=None, min_length=1, max_length=200)
    job: dict | None = Field(default=None, max_length=80)


class InspectApplicationFormRequest(StrictModel):
    url: str = Field(min_length=1, max_length=2000)


class FillApplicationFormRequest(StrictModel):
    expected_form_fingerprint: str = Field(min_length=64, max_length=64)
    employer_confirmed: Literal[True]


class DraftRequest(StrictModel):
    job_id: str
    cover_letter: bool = True
    tailor_resume: bool = False
    resume_variant_id: str | None = None
    cover_letter_base_id: str | None = None
    refresh: bool = False


def material_view(row):
    return {**row, 'base_id': row['id'], 'kind': {'resume_variant': 'resume', 'cover_letter_base': 'cover_letter'}.get(row['kind'], row['kind'])}

ROOT = Path(__file__).resolve().parents[3]
LOCAL_SCOPE = "local-candidate"


def create_app(data_dir=None):
    store = Store(Path(data_dir or os.getenv("CAREER_DATA_DIR", ROOT / ".data")))
    @asynccontextmanager
    async def lifespan(app):
        refresh_imports(store, LOCAL_SCOPE)
        if os.getenv('CAREER_ISOLATED_PROFILE') != '1':
            views.read()
        yield

    app = FastAPI(title="Career Agent — local development", version="0.1.0", lifespan=lifespan)
    app.state.store = store
    app.include_router(settings_router(store))
    app.include_router(costs_router(store, LOCAL_SCOPE))
    app.include_router(monid_connection_router(store.app_path.parent))
    app.include_router(recruiter_router(store, LOCAL_SCOPE))
    app.include_router(finder_router(store, LOCAL_SCOPE))
    views = DeckViews(store, LOCAL_SCOPE)
    app.include_router(deck_router(store, LOCAL_SCOPE, views))
    app.include_router(receipt_router(store, LOCAL_SCOPE))
    app.include_router(followup_router(store, LOCAL_SCOPE))
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])
    web_port = os.getenv("CAREER_WEB_PORT", "3000")
    api_port = os.getenv("CAREER_API_PORT", "8000")
    local_origins = {f"http://localhost:{web_port}", f"http://127.0.0.1:{web_port}", f"http://127.0.0.1:{api_port}"}

    @app.middleware("http")
    async def local_write_guard(request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            cross_origin = request.headers.get("sec-fetch-site") in ("cross-site", "same-site")
            if (origin is not None and origin not in local_origins) or (origin is None and cross_origin):
                return JSONResponse({"detail": "Local requests only"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health")
    def health():
        return {"status": "ok", "mode": "local-only"}

    @app.post("/applications/import")
    def import_applications(body: HistoryImport):
        try:
            return import_history(store, LOCAL_SCOPE, body)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/applications/history")
    def history():
        from .applications import tracker_history
        return tracker_history(store, LOCAL_SCOPE)

    @app.get("/state")
    def state(developer: bool = False):
        from .google_tools import GoogleTools

        snapshot = store.snapshot(LOCAL_SCOPE)
        runs = [r for r in store.runs(LOCAL_SCOPE) if r.get("mode") in ("anthropic", "codex", "openai", "claude", "gemini") and r.get("source") != "fixtures"
                and r.get("result_type") != "review_packet"]
        for run in runs:
            run["cost"] = store.run_cost(LOCAL_SCOPE, run["id"])
            run["stale"] = writing_inputs_changed(store, LOCAL_SCOPE, run) if run.get('result_type') == 'writing' else (run.get("job") != store.get(LOCAL_SCOPE, "job", run.get("job", {}).get("id", ""))) if run.get("result_type") == "research" else run["snapshot"] != (store.discovery_snapshot(LOCAL_SCOPE) if run.get("result_type") == "discovery" else snapshot)
            if not developer:
                run.pop("snapshot", None)
        config = settings(store.app_path.parent)
        provider = readiness(config)
        result = {"preferences": snapshot["preferences"],
                  "jobs": [j for j in store.all(LOCAL_SCOPE, "job") if not j.get("is_fixture")], "feedback": store.all(LOCAL_SCOPE, "feedback"),
                  "documents": [{"id": d["id"], "name": d["name"], "characters": len(d["text"]), "original_available": bool(d.get("original_file"))} for d in store.all(LOCAL_SCOPE, "document")],
                  "runs": runs, "agents": catalog(), "provider": {**provider, "model_ready": provider["ready"], "model_missing": provider["missing"]},
                   "experiment_budget": store.experiment_budget(),
                   "gmail_connected": GoogleTools(store.app_path.parent).status(refresh=False)['connected'],
                  "usage": store.usage(LOCAL_SCOPE), "live_enabled": config["CAREER_ALLOW_LIVE"] == "1",
                  "model": provider["model"], "harness_version": "opportunity-v0.12"}
        # Local diagnostic view, not a hosted authorization boundary.
        result.update(applications=[{**a, 'form_preview': store.get(LOCAL_SCOPE, 'application_form', a['id'])} for a in list_applications(store, LOCAL_SCOPE)],
                      application_reviews=review_queue(store, LOCAL_SCOPE),
                      application_profile=get_application_profile(store, LOCAL_SCOPE),
                      application_tracker=tracker_summary(store, LOCAL_SCOPE),
                      learning_reviews=store.all(LOCAL_SCOPE, "learning_review")[:100],
                      fit_replays=store.all(LOCAL_SCOPE, "fit_replay")[:10],
                      materials=[material_view(m) for m in list_materials(store, LOCAL_SCOPE)],
                      writing_runs=[r for r in runs if r.get('result_type') == 'writing'],
                      campaigns=[campaign_view(store, LOCAL_SCOPE, c) for c in store.all(LOCAL_SCOPE, 'campaign')])
        if result['application_reviews']:
            criteria = criteria_from_facts(profile_facts(store, LOCAL_SCOPE))
            for review in result['application_reviews']:
                job = store.get(LOCAL_SCOPE, 'job', review['job_id']) or {}
                review['criteria_match'] = match_criteria(job, criteria).model_dump()
        if developer:
            result.update(facts=snapshot["facts"], procedures=store.all(LOCAL_SCOPE, "procedure"),
                          episodes=store.episodes(LOCAL_SCOPE))
        return result

    @app.put("/preferences")
    def preferences(body: Preferences):
        if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", b) for b in body.boards):
            raise HTTPException(422, "Use employer board slugs, not URLs")
        if any(not re.fullmatch(r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\.)+[A-Za-z]{2,63}", d) or d.lower().endswith((".local", ".internal", ".localhost")) for d in body.source_domains):
            raise HTTPException(422, "Use public domain names, without URLs or paths")
        if body.remote == "required" and body.workplace_types and "remote" not in body.workplace_types:
            raise HTTPException(422, "Remote required conflicts with selected workplace types")
        return store.put(LOCAL_SCOPE, "settings", "preferences", body.model_dump())

    def import_upload(file, data, source_kind):
        filename = file.filename or ''
        suffix = Path(filename).suffix.lower()
        if suffix not in MEDIA_TYPES or (source_kind == 'linkedin' and suffix != '.pdf'):
            raise HTTPException(415, 'Use an uploaded LinkedIn PDF or a PDF, DOCX, TXT or Markdown resume.')
        allowed = {MEDIA_TYPES[suffix], 'application/octet-stream'}
        if suffix in ('.md', '.markdown'):
            allowed.add('text/plain')
        if file.content_type and file.content_type.split(';')[0] not in allowed:
            raise HTTPException(415, 'File type does not match the filename.')
        if len(data) > 5_000_000:
            raise HTTPException(413, 'Maximum upload size is 5 MB')
        try:
            return import_document(store, LOCAL_SCOPE, data, filename, source_kind)
        except RuntimeError as exc:
            raise HTTPException(502, 'Profile extraction failed. See the local provider trace.') from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post('/profile/import/{source_kind}')
    def upload_profile_document(source_kind: Literal['resume', 'linkedin'], file: UploadFile):
        return import_upload(file, file.file.read(5_000_001), source_kind)

    @app.get('/profile')
    def profile():
        return candidate_profile(store, LOCAL_SCOPE)

    @app.patch('/profile/facts/{fact_id}')
    def correct_profile_fact(fact_id: str, body: ProfileEdit):
        try:
            return edit_fact(store, LOCAL_SCOPE, fact_id, body.answer)
        except KeyError:
            raise HTTPException(404, 'Fact not found')
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.delete('/profile/facts/{fact_id}')
    def decline_profile_fact(fact_id: str):
        try:
            return edit_fact(store, LOCAL_SCOPE, fact_id)
        except KeyError:
            raise HTTPException(404, 'Fact not found')
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get('/profile/intake/status')
    def interview_status():
        interview = store.get(LOCAL_SCOPE, 'settings', 'interview') or {}
        return dict(started=bool(store.get(LOCAL_SCOPE, 'settings', 'finder_criteria')),
                    resume_step=None if interview.get('confirmed') else interview.get('session', {}).get('tap_step'))

    @app.get('/profile/letter')
    def letter_settings():
        return interview_intake.letter_settings(store, LOCAL_SCOPE)

    @app.post('/profile/letter')
    def update_letter_settings(body: interview_intake.Letter):
        save_letter_settings(store, LOCAL_SCOPE, body.model_dump())
        return body

    @app.post('/profile/intake/resume')
    def intake_resume(file: UploadFile, enrich: bool = False):
        content = file.file.read(5_000_001)
        if not content or len(content) > 5_000_000:
            raise HTTPException(422, 'Choose a nonempty résumé up to 5 MB.')
        try:
            return import_resume(store, LOCAL_SCOPE, file.filename or '', content, enrich=enrich)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get('/profile/intake')
    def interview_draft():
        return interview_intake.interview(store, LOCAL_SCOPE)

    @app.post('/profile/intake')
    def interview_turn(body: interview_intake.Turn):
        try:
            return interview_intake.interview(store, LOCAL_SCOPE, body)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get('/profile/onboarding')
    def setup():
        facts = onboarding.interview_facts(store, LOCAL_SCOPE)
        policy = read_policy(store, LOCAL_SCOPE)
        fields = onboarding.questions(facts)
        for field in fields:
            if field['id'] in policy:
                field['answer'] = str(policy[field['id']])
        return dict(questions=fields, policy=policy, submit_enabled=submit_enabled(),
                    threshold=engine_criteria(saved_settings(store, LOCAL_SCOPE)).apply_threshold,
                    timezone=store.preferences(LOCAL_SCOPE)['timezone'],
                    documents=sorted({f['source_kind'] for f in facts if f['category'] == 'document'}))

    @app.post('/profile/onboarding/answers')
    def setup_answer(body: InterviewAnswer):
        try:
            return record_onboarding_answer(store, LOCAL_SCOPE, body.question_id, body.answer)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get('/profile/onboarding/optional')
    def optional_answers():
        facts = onboarding.interview_facts(store, LOCAL_SCOPE)
        saved = []
        for fact in facts:
            key = fact['key']
            if key in onboarding.FACT_KEYS or fact['status'] != 'active' or fact['confidence'] < 0.8:
                continue
            if fact['source_kind'] not in ('interview', 'user_edit'):
                continue
            if key in PROMPTS or key.startswith(('stories.', 'skill_evidence.', 'application.work_authorization.',
                                                'application.visa_sponsorship.')):
                label = PROMPTS.get(key) or key.replace('_', ' ').replace('.', ' · ')
                saved.append(dict(id=fact['id'], label=label, answer=fact['quote']))
        return dict(pending=onboarding.optional_questions(facts), saved=saved)

    @app.put('/profile/autonomy')
    def update_policy(body: ApplyPolicy):
        return save_policy(store, LOCAL_SCOPE, **body.model_dump())

    @app.get('/profile/interview/next')
    def interview_questions(limit: int = Query(5, ge=1, le=100)):
        return next_questions(onboarding.interview_facts(store, LOCAL_SCOPE), limit=limit)

    @app.post('/profile/interview/answers')
    def interview_answer(body: InterviewAnswer):
        try:
            return record_answer(store, LOCAL_SCOPE, body.question_id, body.answer)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get('/profile/criteria')
    def profile_criteria():
        return criteria_from_facts(profile_facts(store, LOCAL_SCOPE))

    @app.post('/profile/criteria/match')
    def match_profile_criteria(body: CriteriaMatchRequest):
        if (body.job is None) == (body.job_id is None):
            raise HTTPException(422, 'Supply a job object or one saved job ID.')
        job = store.get(LOCAL_SCOPE, 'job', body.job_id) if body.job_id else body.job
        if job is None:
            raise HTTPException(404, 'Job not found')
        return match_criteria(job, profile_criteria())

    @app.post("/documents")
    def document(file: UploadFile, kind: Literal["resume", "cover_letter"] = "resume",
                 preferred: bool = False, optional: bool = False):
        data = file.file.read(5_000_001)
        if kind == 'resume':
            return {**import_upload(file, data, kind), 'message': 'Base resume and profile facts saved.'}
        if len(data) > 5_000_000:
            raise HTTPException(413, "Cover letter must be 5 MB or smaller.")
        name = Path(file.filename or "letter.txt").name
        if name.lower().endswith(".pdf"):
            try:
                choice = LetterChoice(mode='pdf', optional=optional)
                policy = save_choice(store, LOCAL_SCOPE, choice, pdf=data)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
            return {'id': policy.pdf_sha256, 'message': 'Original cover letter PDF saved.'}
        if not name.lower().endswith(".txt"):
            raise HTTPException(415, "Use a PDF or UTF-8 TXT file.")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise HTTPException(422, "Choose a UTF-8 text file.") from None
        text = text.strip()[:40000]
        if len(text) < 20:
            raise HTTPException(422, "Enter at least 20 characters for a text letter.")
        material = save_material(store, LOCAL_SCOPE, kind='cover_letter_base', name=name, text=text, preferred=preferred)
        return {'id': material['id'], 'preferred': material['preferred'], 'message': 'Optional cover letter saved.'}

    @app.get('/documents/{id}/original')
    def original_document(id: str):
        document = store.get(LOCAL_SCOPE, 'document', id) or store.get(LOCAL_SCOPE, 'profile_document', id)
        original = (document or {}).get('original_file', {})
        key = original.get('storage_key', '')
        if not key or Path(key).name != key:
            raise HTTPException(404, 'Upload the original resume file again')
        path = store.app_path.parent / 'uploads' / key
        if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != original.get('sha256'):
            raise HTTPException(409, 'Original resume file missing or changed; upload again')
        return FileResponse(path, media_type=original['media_type'], filename=document['name'])

    @app.get('/documents/{id}')
    def read_document(id: str):
        document = store.get(LOCAL_SCOPE, 'document', id) or store.get(LOCAL_SCOPE, 'profile_document', id)
        if not document:
            raise HTTPException(404, 'Document not found')
        extracted = document_source(document)
        return {**document, 'text': extracted['text'], 'normalization': extracted['normalization']}

    @app.put('/materials')
    def material(body: MaterialRequest):
        kind = {'resume': 'resume_variant', 'cover_letter': 'cover_letter_base'}.get(body.kind, body.kind)
        try:
            return material_view(save_material(store, LOCAL_SCOPE, kind, body.name, body.text,
                                              role_family=body.role_family, material_id=body.base_id,
                                              expected_version=body.expected_version, preferred=body.preferred))
        except ValueError as exc:
            raise HTTPException(409, str(exc))

    @app.get('/materials/{id}/versions')
    def versions(id: str):
        return material_versions(store, LOCAL_SCOPE, id)

    @app.post("/jobs/{id:path}/feedback")
    def feedback(id: str, body: Feedback):
        if not store.get(LOCAL_SCOPE, "job", id):
            raise HTTPException(404, "Job not found")
        result = save_feedback(store, LOCAL_SCOPE, id, body.model_dump())
        replay_saved_jobs(store, LOCAL_SCOPE)
        return result

    @app.post('/learning/replay')
    def replay_fit():
        return replay_saved_jobs(store, LOCAL_SCOPE)

    @app.get('/learning/replays/{id}/events')
    def replay_events(id: str):
        return store.events(LOCAL_SCOPE, id)

    @app.put('/applications/profile')
    def application_profile(body: ApplicationProfile):
        return save_application_profile(store, LOCAL_SCOPE, body.model_dump())

    @app.post('/applications/prepare')
    def prepare_base_application(body: PrepareApplicationRequest):
        try:
            return prepare_application(store, LOCAL_SCOPE, **body.model_dump())
        except ValueError as exc:
            raise HTTPException(409, str(exc))

    @app.post('/applications/{id}/refresh')
    def refresh_base_application(id: str, body: RefreshApplicationRequest):
        try:
            return refresh_application(store, LOCAL_SCOPE, id, **body.model_dump())
        except ValueError as exc:
            raise HTTPException(409, str(exc))

    @app.post('/applications/{id}/approve')
    def approve_reviewed_application(id: str, body: ApproveApplicationRequest):
        try:
            approve_application(store, LOCAL_SCOPE, body.job_id, id, body.draft_version, approved_by=LOCAL_SCOPE)
            return submit_approved_application(store, LOCAL_SCOPE, body.job_id, id, body.draft_version)
        except (ValueError, BrowserStop) as exc:
            raise HTTPException(409, str(exc))

    @app.post('/applications/sync-gmail')
    def sync_application_gmail():
        try:
            return sync_gmail(store, LOCAL_SCOPE)
        except ValueError as exc:
            raise HTTPException(502, str(exc))

    @app.post('/applications/{id}/events')
    def record_tracker_event(id: str, body: ApplicationEventRequest):
        try:
            return record_application_event(store, LOCAL_SCOPE, id, **body.model_dump())
        except ValueError as exc:
            raise HTTPException(409, str(exc))

    @app.post('/applications/{id}/inspect-form')
    def inspect_form(id: str, body: InspectApplicationFormRequest):
        try:
            return inspect_application_form(store, LOCAL_SCOPE, id, body.url)
        except (ValueError, BrowserStop) as exc:
            raise HTTPException(409, str(exc))

    @app.post('/applications/{id}/fill-form')
    def fill_form(id: str, body: FillApplicationFormRequest):
        try:
            return fill_application_form(store, LOCAL_SCOPE, id, body.expected_form_fingerprint,
                                         employer_confirmed=body.employer_confirmed)
        except (ValueError, BrowserStop) as exc:
            raise HTTPException(409, str(exc))

    @app.get('/applications/{id}/trace')
    def application_trace(id: str):
        return store.events(LOCAL_SCOPE, id)

    def require_experiment_capacity():
        budget = store.experiment_budget()
        if budget and (budget['status'] != 'active' or budget['remaining_usd'] <= 0):
            raise HTTPException(409, "Experiment allowance paused or exhausted; no work queued")

    @app.post("/runs", status_code=202)
    def create_run(body: RunRequest):
        require_experiment_capacity()
        provider = readiness()
        if not provider["ready"]:
            raise HTTPException(409, "Run setup incomplete: " + "; ".join(provider["missing"]))
        if body.source == "greenhouse" and not store.preferences(LOCAL_SCOPE)["boards"]:
            raise HTTPException(422, "Add at least one employer board in Search settings")
        return {"id": store.enqueue(LOCAL_SCOPE, body.model_dump())}

    @app.post('/writing', status_code=202)
    def writing(body: DraftRequest):
        job = store.get(LOCAL_SCOPE, 'job', body.job_id)
        if not job or job.get('is_fixture'):
            raise HTTPException(404, 'Choose an observed live job')
        args = {'tailor_resume': body.tailor_resume, 'include_cover_letter': body.cover_letter, 'resume_variant_id': body.resume_variant_id,
                'cover_letter_base_id': body.cover_letter_base_id}
        try:
            existing = enqueue_writing(store, LOCAL_SCOPE, job, create=False, **args)
            if existing:
                return {'id': existing, 'reused': True}
            require_experiment_capacity()
            if not readiness()['ready']:
                raise HTTPException(409, 'Configure the model before preparing drafts')
            return {'id': enqueue_writing(store, LOCAL_SCOPE, job, **args), 'reused': False}
        except ValueError as exc:
            raise HTTPException(409, str(exc))

    @app.get('/journeys')
    def journeys():
        from .journeys import view
        return [view(store,{k:v for k,v in row.items() if k not in ('materials_snapshot','preferences_snapshot')}) for row in store.all(LOCAL_SCOPE,'journey')]

    @app.post('/journeys', status_code=202)
    def start_journey(body: JourneyRequest):
        from .journeys import create,launch
        try:
            row=create(store,body.source,max_results=body.max_results,cover_letter=body.cover_letter)
            launch(store,row['id'])
            return {'id':row['id'],'status':row['status']}
        except ValueError as exc:raise HTTPException(409,str(exc))

    @app.post('/journeys/{id}/answers')
    def journey_answers(id: str, body: dict):
        from .journeys import save_answers
        try:return save_answers(store,id,body.get('answers',{}))
        except ValueError as exc:raise HTTPException(422,str(exc))

    @app.post('/journeys/{id}/resume', status_code=202)
    def resume_journey(id: str, job_id: str | None = None):
        from .journeys import resume
        try:return resume(store,id,job_ids=[job_id] if job_id else None)
        except ValueError as exc:raise HTTPException(409,str(exc))

    @app.post('/campaigns', status_code=202)
    def campaign(body: CampaignRequest):
        require_experiment_capacity()
        state = readiness()
        if not state['ready']:
            raise HTTPException(409, 'Campaign setup incomplete: ' + '; '.join(state['missing']))
        if body.source == 'greenhouse' and not store.preferences(LOCAL_SCOPE)['boards']:
            raise HTTPException(422, 'Configure at least one employer board')
        try:
            return campaign_view(store, LOCAL_SCOPE, create_campaign(store, LOCAL_SCOPE, body.model_dump()))
        except ValueError as exc:
            raise HTTPException(409, str(exc))

    @app.post('/campaigns/{id}/resume', status_code=202)
    def resume(id: str):
        require_experiment_capacity()
        try:
            return resume_campaign(store, LOCAL_SCOPE, id)
        except ValueError as exc:
            raise HTTPException(409, str(exc))

    @app.post("/research", status_code=202)
    def create_research(body: ResearchRequest):
        job = store.get(LOCAL_SCOPE, 'job', body.job_id)
        if not job or job.get('is_fixture'):
            raise HTTPException(404, "Choose an observed live job")
        if not known_employer(job.get('company')):
            raise HTTPException(409, "Employer identity is missing; refresh the posting before researching it")
        if job.get('availability') in ('closed', 'unreadable'):
            raise HTTPException(409, "This posting is closed or unreadable")
        try:
            store.assert_job_usable(LOCAL_SCOPE, job)
        except ValueError as exc:
            raise HTTPException(409, str(exc))
        cached = store.enqueue_research(LOCAL_SCOPE, job, body.agents, refresh=body.refresh, create=False)
        if cached:
            return {'runs': cached, 'reused': True}
        require_experiment_capacity()
        if not readiness()["ready"]:
            raise HTTPException(409, "Research requires a configured model provider")
        parents = [r for r in store.runs(LOCAL_SCOPE) if r.get('result_type') == 'discovery'
                   and any(j['id'] == body.job_id for j in r.get('jobs', []))]
        ids = store.enqueue_research(LOCAL_SCOPE, job, body.agents, refresh=body.refresh,
                                     parent_run_id=parents[0]['id'] if parents else None)
        return {'runs': ids}

    @app.get("/runs/{id}/events")
    def events(id: str):
        return store.events(LOCAL_SCOPE, id)

    @app.get("/runs/{id}/trace")
    def trace(id: str):
        run = next((r for r in store.runs(LOCAL_SCOPE) if r['id'] == id), None)
        if not run:
            raise HTTPException(404, "Run not found")
        return JSONResponse(redact({"trace_version": 1, "run": run,
            "cost": store.run_cost(LOCAL_SCOPE, id), "events": store.events(LOCAL_SCOPE, id)}),
            headers={"Content-Disposition": f'attachment; filename="trace-{id}.json"'})

    @app.get("/agents/{id}")
    def agent(id: str):
        result = inspect_agent(store, LOCAL_SCOPE, id)
        if not result:
            raise HTTPException(404, "Agent not found")
        return result

    @app.post("/runs/{id}/review")
    def review(id: str, body: QualityReview):
        run = next((r for r in store.runs(LOCAL_SCOPE) if r["id"] == id), None)
        if not run or run["status"] not in ("completed", "partial") or run.get("mode") not in ("anthropic", "codex", "openai", "claude", "gemini"):
            raise HTTPException(409, "Review a completed live run")
        result = store.put(LOCAL_SCOPE, "quality_review", id, {
            **body.model_dump(), "agent": run.get("agent", "opportunity"), "rubric": "run-review.v1",
            "earned": body.relevance + body.grounding, "possible": 2, "reviewer": "human",
        })
        store.event(LOCAL_SCOPE, id, "quality_review", result)
        return result

    return app


if os.getenv('CAREER_DESKTOP') != '1':
    app = create_app()

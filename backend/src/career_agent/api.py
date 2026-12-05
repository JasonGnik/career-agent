import io
import hashlib
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException, UploadFile, Request, Query
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse, FileResponse
from pypdf import PdfReader
from .models import Preferences, Feedback, RunRequest, QualityReview
from .deck_api import deck_router
from .finder.api import finder_router
from .config import readiness, settings
from .workflow_models import ResearchRequest, JourneyRequest
from .research_models import known_employer
from .registry import catalog, inspect_agent
from .store import Store
from .tracing import redact
from .profile_facts import (MEDIA_TYPES, candidate_profile, edit_fact, import_document,
                            profile_facts, record_answer, refresh_imports)
from .career_interview import next_questions
from .criteria import criteria_from_facts, match_criteria
from .learning import save_feedback, replay_saved_jobs
from .packet_materials import interview_postings, packet_inputs, read_packet, verified_file
from .packet_feedback import PacketNotFound, apply_feedback, feedback_history, revert_feedback
from .packet_revision import FeedbackRequest, RevertRequest
from .review_packets import BuildPacketRequest, build_packet
from .application_approvals import ApproveApplicationRequest, approve_application, review_queue
from .applying import submit_approved_application
from .application_browser import inspect_application_form, fill_application_form
from .applications import (ApplicationProfile, PrepareApplicationRequest, RefreshApplicationRequest,
    ApplicationEventRequest, save_application_profile, get_application_profile, prepare_application,
    refresh_application, record_application_event, list_applications, tracker_summary)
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
        yield

    app = FastAPI(title="Career Agent — local development", version="0.1.0", lifespan=lifespan)
    app.state.store = store
    app.include_router(deck_router(store, LOCAL_SCOPE))
    app.include_router(finder_router(store, LOCAL_SCOPE))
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

    @app.get("/state")
    def state(developer: bool = False):
        snapshot = store.snapshot(LOCAL_SCOPE)
        runs = [r for r in store.runs(LOCAL_SCOPE) if r.get("mode") == "anthropic" and r.get("source") != "fixtures"]
        for run in runs:
            run["cost"] = store.run_cost(LOCAL_SCOPE, run["id"])
            if run.get('result_type') == 'review_packet':
                run['stale'] = run['snapshot']['input_hash'] != packet_inputs(store, LOCAL_SCOPE, run['job']['id'])
            else:
                run["stale"] = writing_inputs_changed(store, LOCAL_SCOPE, run) if run.get('result_type') == 'writing' else (run.get("job") != store.get(LOCAL_SCOPE, "job", run.get("job", {}).get("id", ""))) if run.get("result_type") == "research" else run["snapshot"] != (store.discovery_snapshot(LOCAL_SCOPE) if run.get("result_type") == "discovery" else snapshot)
            if not developer:
                run.pop("snapshot", None)
        result = {"preferences": snapshot["preferences"],
                  "jobs": [j for j in store.all(LOCAL_SCOPE, "job") if not j.get("is_fixture")], "feedback": store.all(LOCAL_SCOPE, "feedback"),
                  "documents": [{"id": d["id"], "name": d["name"], "characters": len(d["text"]), "original_available": bool(d.get("original_file"))} for d in store.all(LOCAL_SCOPE, "document")],
                  "runs": runs, "agents": catalog(), "provider": {**readiness(), "model_ready": readiness(require_search=False)["ready"], "model_missing": readiness(require_search=False)["missing"]},
                  "experiment_budget": store.experiment_budget(),
                  "usage": store.usage(LOCAL_SCOPE), "live_enabled": readiness()["ready"],
                  "model": readiness()["model"], "harness_version": "opportunity-v0.12"}
        # Local diagnostic view, not a hosted authorization boundary.
        result.update(applications=[{**a, 'form_preview': store.get(LOCAL_SCOPE, 'application_form', a['id'])} for a in list_applications(store, LOCAL_SCOPE)],
                      application_reviews=review_queue(store, LOCAL_SCOPE),
                      application_profile=get_application_profile(store, LOCAL_SCOPE),
                      application_tracker=tracker_summary(store, LOCAL_SCOPE),
                      learning_reviews=store.all(LOCAL_SCOPE, "learning_review")[:100],
                      fit_replays=store.all(LOCAL_SCOPE, "fit_replay")[:10],
                      materials=[material_view(m) for m in list_materials(store, LOCAL_SCOPE)],
                      writing_runs=[r for r in runs if r.get('agent') == 'writing' and r.get('result_type') != 'review_packet'],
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

    @app.get('/profile/interview/next')
    def interview_questions(limit: int = Query(5, ge=1, le=100)):
        return next_questions(profile_facts(store, LOCAL_SCOPE), postings=interview_postings(store, LOCAL_SCOPE), limit=limit)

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
    def document(file: UploadFile, kind: Literal["resume", "cover_letter"] = "resume", preferred: bool = False):
        data = file.file.read(5_000_001)
        if kind == 'resume':
            return {**import_upload(file, data, kind), 'message': 'Base resume and profile facts saved.'}
        if len(data) > 5_000_000:
            raise HTTPException(413, "Resume must be smaller than 5 MB")
        name = Path(file.filename or "resume.txt").name
        try:
            if name.lower().endswith(".pdf"):
                reader = PdfReader(io.BytesIO(data))
                if reader.is_encrypted or len(reader.pages) > 15:
                    raise ValueError("Unsupported PDF")
                text = "\n".join((page.extract_text() or "")[:20000] for page in reader.pages)
            elif name.lower().endswith(".txt"):
                text = data.decode("utf-8")
            else:
                raise HTTPException(415, "Use a text-based PDF or UTF-8 TXT file")
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(422, "Could not read this resume. Try a text-based PDF or TXT export.")
        text = text.strip()[:40000]
        if len(text) < 20:
            raise HTTPException(422, "No readable text found. Scanned PDFs need a text export.")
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

    @app.post('/jobs/{job_id:path}/review-packet')
    def build_review_packet(job_id: str, body: BuildPacketRequest):
        if len(job_id) > 200:
            raise HTTPException(422, 'Job ID exceeds 200 characters')
        try:
            return build_packet(store, LOCAL_SCOPE, job_id, body)
        except KeyError as exc:
            if not store.get(LOCAL_SCOPE, 'job', job_id):
                raise HTTPException(404, 'Job not found') from exc
            raise
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get('/review-packets')
    def list_open_packets():
        """Index saved materials, including packets built before an employer form is prepared."""
        from .relevance import QUEUE_TIERS, queue_rank
        applications = {a['job_id']: a for a in list_applications(store, LOCAL_SCOPE)}
        rows = []
        for head in store.all(LOCAL_SCOPE, 'review_packet_head'):
            job_id = head['id']
            application = applications.get(job_id)
            if application and application['status'] not in ('prepared', 'needs_input'):
                continue
            attempt = store.get(LOCAL_SCOPE, 'submission_attempt', application['id']) if application else None
            job = store.get(LOCAL_SCOPE, 'job', job_id) or {}
            if job.get('fit_tier') not in QUEUE_TIERS:
                continue
            rows.append((queue_rank(job), {'job_id': job_id, 'packet_version': head['draft_version'],
                                          'attempt_status': attempt['status'] if attempt else None}))
        return [packet for _, packet in sorted(rows, key=lambda item: item[0])]

    def packet_action(action, job_id, *args):
        try:
            return action(store, LOCAL_SCOPE, job_id, *args)
        except PacketNotFound as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(503, 'The model request failed. Inspect the writing trace before retrying.') from exc

    @app.post('/review-packets/{job_id:path}/feedback')
    def revise_packet(job_id: str, body: FeedbackRequest):
        return packet_action(apply_feedback, job_id, body)

    @app.get('/review-packets/{job_id:path}/history')
    def packet_history(job_id: str):
        return packet_action(feedback_history, job_id)

    @app.post('/review-packets/{job_id:path}/revert')
    def revert_packet(job_id: str, body: RevertRequest):
        return packet_action(revert_feedback, job_id, body)

    @app.get('/jobs/{job_id:path}/review-packet')
    def get_review_packet(job_id: str):
        try:
            packet = read_packet(store, LOCAL_SCOPE, job_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if packet is None:
            raise HTTPException(404, 'Review packet not found')
        return packet

    @app.get('/jobs/{job_id:path}/review-packet/{version}/{filename}')
    def download_packet_file(job_id: str, version: str, filename: Literal['resume.pdf', 'resume.docx', 'cover-letter.pdf', 'cover-letter.docx']):
        try:
            packet = read_packet(store, LOCAL_SCOPE, job_id, version)
            if packet is None or filename not in packet['file_hashes']:
                raise HTTPException(404, 'This packet has no such attachment')
            item = verified_file(store, LOCAL_SCOPE, packet, filename)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return FileResponse(item['path'], filename=filename)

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

    @app.post('/applications/{id}/events')
    def record_manual_application_event(id: str, body: ApplicationEventRequest):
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
        provider = readiness(require_search=body.source == 'web')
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
            if not readiness(require_search=False)['ready']:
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
        state = readiness(require_search=body.source == 'web' or body.company_research or body.recruiter_research)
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
        if not readiness()["ready"] or not settings().get("TAVILY_API_KEY"):
            raise HTTPException(409, "Research requires configured Anthropic and Tavily connections")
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
        if not run or run["status"] not in ("completed", "partial") or run.get("mode") != "anthropic":
            raise HTTPException(409, "Review a completed live run")
        result = store.put(LOCAL_SCOPE, "quality_review", id, {
            **body.model_dump(), "agent": run.get("agent", "opportunity"), "rubric": "run-review.v1",
            "earned": body.relevance + body.grounding, "possible": 2, "reviewer": "human",
        })
        store.event(LOCAL_SCOPE, id, "quality_review", result)
        return result

    return app


app = create_app()

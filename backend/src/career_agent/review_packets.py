"""Build one inspectable, versioned review packet from the same facts and form as preparation."""
import hashlib
import json
from typing import Literal

import httpx
from pydantic import Field, field_validator

from .application_judgment import answers_for_job
from .application_tools import application_job_context
from .applications import _resume
from .ats_drafting import draft_evidence, draft_form
from .ats_forms import read_form
from .ats_locations import posting_country
from .ats_schema import ApplicationForm, parse_posting
from .cover_letter import build_cover_letter, cover_fields, posting_context, posting_evidence
from .config import readiness
from .criteria import criteria_from_facts, match_criteria
from .models import StrictModel
from .packet_materials import packet_inputs, read_packet, save_packet
from .packet_writing import packet_writers
from .profile_facts import profile_facts
from .profile_projection import ADEQUATE_CONFIDENCE, project_application
from .relevance import queue_candidates
from .store import ident
from .tailoring import tailor_resume
from .tailoring_render import render_cover, render_resume


class BuildPacketRequest(StrictModel):
    document_id: str | None = Field(default=None, min_length=1, max_length=200)
    form: ApplicationForm | None = None
    resume_format: Literal['pdf', 'docx'] = 'pdf'
    include_cover_letter: bool = True
    cover_letter_base_id: str | None = Field(default=None, min_length=1, max_length=200)
    use_model: bool = False
    refresh_form: bool = False

    @field_validator('form', mode='before')
    @classmethod
    def bound_capture(cls, value):
        if isinstance(value, dict) and len(json.dumps(value)) > 256_000:
            raise ValueError('Form capture exceeds 256 KB')
        return value


def select_review_focus(resume, cover_letter, answers, criteria, *, form_available=True):
    for section, material, rows in [('resume', resume, resume['diff']),
                                    ('cover_letter', cover_letter, cover_letter['sentences'])]:
        flagged = next((row for row in rows if row.get('flags') or row.get('grounded') is False), {})
        reasons = material.get('flags') or flagged.get('flags')
        if reasons or flagged:
            return section, (reasons[0][:180] if reasons else 'A claim needs an evidence check.')
    if not form_available:
        return 'answers', 'The employer form is unavailable. Its required answers are unknown.'
    groups = {}
    for key, answer in answers.items():
        if answer['required']:
            groups.setdefault(answer.get('alternative_group') or key, []).append(answer)
    for group in groups.values():
        if not any(a['value'] is not None and not a['needs_review'] and a['confidence'] >= ADEQUATE_CONFIDENCE
                   for a in group):
            return 'answers', 'Check the required answer for ' + group[0]['label'][:100] + '.'
    for answer in answers.values():
        if answer['value'] is not None and answer['needs_review']:
            return 'answers', 'Check the suggested answer for ' + answer['label'][:100] + '.'
    for item in criteria['items']:
        if item['status'] == 'miss':
            return 'job', item['detail'][:180]
    changes = sum(resume['summary'].get(status, 0) for status in ('reordered', 'reworded', 'dropped', 'added'))
    if changes >= 3:
        return 'resume', f'{changes} resume lines changed. Compare them with the base.'
    return None, 'No section needs priority review.'


def job_form(store, scope, job, form, previous):
    board = job.get('board_token') or job.get('board') or ''
    posting = parse_posting(job.get('url'), board=board, saved_id=job['id'])
    if not posting:
        binding = store.get(scope, 'application_destination', job['id']) or {}
        if binding.get('job_id') == job['id']:
            posting = parse_posting(binding.get('url'))
        elif any(a.get('url') == job.get('application_url') and a.get('source') == 'observed_posting_destination'
                 for a in job.get('source_aliases', [])):
            posting = parse_posting(job.get('application_url'))
    if form is None and previous and previous.get('form'):
        form = ApplicationForm.model_validate(previous['form'])
    if form is None and posting:
        try:
            form = read_form(posting)
        except httpx.HTTPError:
            # A failed public read still permits reviewing the writing. Expose unknown answers.
            return None
    if form and (not posting or form.job_id != posting.job_id or form.ats != posting.ats
                 or form.board != posting.board or form.apply_url != posting.apply_url or form.source_url != posting.source_url):
        raise ValueError('Form identity differs from the selected job')
    if form and (len(form.fields) > 500 or len(form.model_dump_json()) > 256_000):
        raise ValueError('Form capture is too large for review')
    return form


def packet_answers(store, scope, job, facts, form, files):
    if form is None:
        return {}, None
    profile = project_application(facts)
    profile['answers'] = answers_for_job(store, scope, job['id'])
    job_answers = (store.get(scope, 'job_answers', job['id']) or {}).get('answers', {})
    draft = draft_form(form, profile, files,
                       job={**job, 'country': posting_country(form)}, job_answers=job_answers,
                       fact_evidence=draft_evidence(facts, profile))
    answers = {}
    for field in form.fields:
        answer = draft.answers[field.id]
        confidence = min((f['confidence'] for f in answer.evidence), default=1.0)
        if answer.value is None:
            confidence = 0.0
        elif answer.needs_review:
            confidence = min(confidence, 0.5)
        answers[field.id] = {**answer.model_dump(), 'confidence': confidence,
                             'label': field.label or field.id, 'required': field.required and field.type != 'hidden',
                             'alternative_group': field.alternative_group}
    return answers, draft.model_dump(exclude={'answers'})


def render_packet_files(resume, letter):
    rendered = {f'resume.{fmt}': render_resume(resume, fmt) for fmt in ('pdf', 'docx')}
    if letter['sentences']:
        rendered.update({f'cover-letter.{fmt}': render_cover(letter, fmt) for fmt in ('pdf', 'docx')})
    return rendered, {name: hashlib.sha256(raw).hexdigest() for name, raw in rendered.items()}


def build_packet(store, scope, job_id, request, *, resume_call=None, cover_call=None):
    previous = read_packet(store, scope, job_id)
    inputs = packet_inputs(store, scope, job_id)
    job = store.get(scope, 'job', job_id)
    if not job:
        raise KeyError(job_id)
    store.assert_job_usable(scope, job)
    doc = _resume(store, scope, request.document_id or (previous or {}).get('source_resume_id'))
    if not doc or not doc['original_available']:
        raise ValueError('Import the base resume before building a packet')
    job['description'] = application_job_context(job)['posting_text']
    if not job['description'] or len(job['description']) > 100_000:
        raise ValueError('Job needs a readable posting of at most 100,000 characters')
    run_id = None
    if not job.get('fit_tier') and request.use_model and readiness(require_search=False)['ready']:
        run_id = ident()
        queue_candidates(store, scope, run_id, [job],
                         prefs=store.preferences(scope), queue_id='review-packet')
        inputs = packet_inputs(store, scope, job_id)
        job = store.get(scope, 'job', job_id)
        store.assert_job_usable(scope, job)
        job['description'] = application_job_context(job)['posting_text']
    form = job_form(store, scope, job, request.form, None if request.refresh_form else previous)
    facts = profile_facts(store, scope)
    if form:
        job['letter_fields'] = cover_fields(form)
    criteria = match_criteria(job, criteria_from_facts(facts)).model_dump()
    with packet_writers(store, scope, job, inputs, request.use_model, run_id=run_id) as call:
        resume = tailor_resume(store, scope, job, resume_id=doc['source_id'],
                               call=resume_call or call)
        letter = build_cover_letter(store, scope, job, resume, call=cover_call or call, include=request.include_cover_letter,
                                    base_id=request.cover_letter_base_id)
    files = {'resume': 'resume.' + request.resume_format}
    if letter['sentences']:
        files['cover_letter'] = 'cover-letter.pdf'
    answers, coverage = packet_answers(store, scope, job, facts, form, files)
    focus, reason = select_review_focus(resume, letter, answers, criteria, form_available=form is not None)
    cited = {fid for line in [*resume['diff'], *letter['attempts']] for fid in line['fact_ids']}
    cited.update(job.get('stretch_evidence', []))
    cited.update(fid for r in resume['requirement_map']['requirements'] for fid in r['fact_ids'])
    # Bundle only cited evidence so the reviewer can inspect a quote without loading the whole profile.
    evidence = {f['id']: {k: f[k] for k in ('key', 'value', 'source_kind', 'source_ref', 'quote', 'confidence')}
                for f in facts if f['id'] in cited}
    if letter['sentences'] or 'posting' in cited:
        evidence['posting'] = posting_evidence(job)
    rendered, hashes = render_packet_files(resume, letter)
    job_snapshot = posting_context(job)
    job_snapshot.update({k: job.get(k) for k in ('title', 'company', 'requirements', 'url', 'fit_tier', 'stretch_evidence')})
    content = dict(job_id=job_id, job=job_snapshot,
                   input_hash=inputs, source_resume_id=doc['source_id'], source_resume_sha256=doc['original_file']['sha256'],
                   resume=resume, cover_letter=letter, evidence=evidence, form=form.model_dump() if form else None, answers=answers,
                   answer_coverage=coverage, criteria=criteria, review_focus=focus, review_focus_reason=reason,
                   file_hashes=hashes, resume_format=request.resume_format)
    return save_packet(store, scope, content, rendered, previous['draft_version'] if previous else None)

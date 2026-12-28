"""Candidate-scoped Apply deck. API, CLI and worker share queue transitions."""
import argparse
from .receipts import save_receipt
from .ats_consent import JOB_CHOICE, explicit_choice, personal_choice
from .file_io import atomic_write, lock_exclusive, private_fd
import hashlib
import io
import json
import os
import re
import wave
from time import sleep
from urllib.parse import urlsplit
from collections import Counter
from contextlib import contextmanager, nullcontext
from dataclasses import asdict
from datetime import date, datetime, timezone
from functools import cache
from pathlib import Path

import httpx
from pydantic import ValidationError

from .answer_fill import factual, fill, revalidate_answers
from .finder.preferences import CLEARANCE_REQUIRED, mandatory
from .ats_consent import biometric, policy_read_confirmation
from .deck_writing import prohibits_writing
from .required_answers import draft_required
from .deck_written import work_sample, written_drafts, writing_sample
from .answer_rules import CATALOG, biometric_review, category, disclosure_fallback, rule_answer, reusable_edit
from .review_drafts import required_draft, review_draft, unanswered_prompt
from .profile_projection import project_application, usable
from .answer_sheet import fact_sheet, form_questions
from .application_judgment import eligibility_question, normalize
from .intake_claims import normalize_edit, valid_value
from .applications import _write
from .ats_drafting import Answer, Draft, outside_applicant_section
from .ats_education import ashby_education_fields, ashby_education_part, prepare_education
from .deck_greenhouse import normalize_hosted_form, read_deck_form
from .ats_forms import PostingClosed
from .form_retry import FormWait, MAX_RETRIES, legacy_failure, read_schema
from .ats_schema import ApplicationForm, FormField, coverage, required_groups, reviewed_form, uses_dom
from .generic_application import parse_deck_posting
from . import account_gate
from .autonomy import ACTIVE_FILL, DailyLimit, PolicyBlocked, require_automatic, require_capacity, require_dispatch
from .config import answer_provider, readiness, settings
from .pick_order import review_ids
from .providers import ProviderLimit
from .deck_answers import (PROJECT_OUTCOME_QUESTION, adjacent_follow_up, answer_memory, deck_evidence, draft_answers, eligibility_country,
                           load_profile, model_question, monthly_salary, motivation_question, narrative_question, posting_salary,
                           project_outcome_parent, record_card_edit, refresh_profile_answers, remember_answer,
                           resolve_follow_ups, resolve_selected_sponsorship,
                           review_question_ids, screening_key, selected_sponsorship_country, selected_sponsorship_fields,
                           selected_letter_answer, standard, status_dates, visa_details_follow_up, writable_letter)
from .deck_browser import EMAIL_VERIFICATION_REASON, dry_run_placeholder_files, fill_approved, submit_enabled
from .deck_profile_answers import reconcile_ashby_education
from .deck_choices import (automatic_salary, CHOICE_PROPOSAL, CHOICE_TYPES, SENSITIVE_PROPOSALS,
                           choice_proposal, sensitive_question)
from .deck_template import keeps_card_letter, render_letter, resolved_template
from .letter_policy import get_policy
from .deck_intake import private_apply_path, template_path
from .finder.job_key import board_employer
from .finder.levels import posting_level
from .finder.seen import WeeklyHistory
from .finder.snapshot import apply_posting_details
from .finder.dossier import dossier
from .deck_writing import letter_pdf, narrative_issue, write_materials
from .ats_locations import label_country
from .deck_workday import fill_workday, workday_draft_only_enabled
from .workday_accounts import WorkdayAccount
from .verification_inbox import approved_workday_link
from .workday_guard import RETRY_DELAYS, TRANSIENT_HTTP
from .posting_guard import clean_posting
from .grounded_writing import grounded_run
from .profile_facts import _replace, profile_facts
from .review_examples import review_examples
from .sources import public_feed
from .submitted_voice import flush_submissions, voice_examples
from .finder.backlog import Backlog, company_applications, company_tags, review_decision, rejected_ids, saved_elsewhere, visible_job_ids
from .finder.listings import ListingHistory
from .finder.ranking import record_feedback, review_score, review_sort_key, signals
from .finder.labels import LABEL_KIND, labels_for
from .finder.model import verdict_band
from .finder.pool import active_ids, remove_unavailable
from .finder.queue import engine_criteria, latest_run, refill, saved_settings
from .finder.fit import evidence, refresh_fit
from .finder.profile import interview_voice, profile_summary, ranking_profile
from .finder.searches import DEFAULT_SEARCH, setting_key
from .review_capacity import (PENDING_REVIEW, REVIEW, chicago_today, daily_capacity_used, week_start,
                              weekly_ids, weekly_target)
from .store import Store, ident, now

KIND = 'apply_card'
PARTIAL_FILL_ATS = {'greenhouse', 'ashby', 'lever'}


def app_id(job_id):
    return 'finder-' + str(int(job_id))


def web_fill_supported(job, form=None, answers=None):
    posting = parse_deck_posting(job.get('employer_url') or job.get('url'))
    if not posting or form is None:
        return posting is not None and not uses_dom(posting.ats)
    if form.get('ats') != posting.ats or form.get('apply_url') != posting.apply_url:
        return False
    fields = form.get('fields', [])
    if posting.ats == 'workday':
        return form.get('job_id') == posting.job_id and all(
            f.get('section') and f['id'].startswith(f['section'] + '/') and
            isinstance((answers or {}).get(f['id']), dict) for f in fields)
    return bool(fields) and all(isinstance((answers or {}).get(f['id']), dict) for f in fields)


def _find_card(db, scope, job_id):
    row = db.execute('SELECT payload FROM records WHERE scope=? AND kind=? AND id=?',
                     (scope, KIND, app_id(job_id))).fetchone()
    return json.loads(row[0]) if row else None


def _card(db, scope, job_id):
    card = _find_card(db, scope, job_id)
    if card is None:
        raise ValueError('Apply card not found.')
    return card


def clearable_ids(db, scope, search_id):
    clearable = [*PENDING_REVIEW, 'closed', 'rejected_by_user', 'dry_run_filled']
    return [row[0] for row in db.execute("""
        SELECT f.id FROM finder_jobs f
        WHERE f.scope=? AND f.search_id=? AND f.status!='applied'
        AND NOT EXISTS (
            SELECT 1 FROM records r WHERE r.scope=f.scope AND r.id='finder-'||f.id
            AND r.kind IN ('application','apply_card','submission_attempt') AND (
                r.kind='submission_attempt' OR json_extract(r.payload,'$.submitted_at') IS NOT NULL
                OR (json_extract(r.payload,'$.accepted_at') IS NOT NULL
                    AND json_extract(r.payload,'$.authorized_submit') IS NOT 0
                    AND json_extract(r.payload,'$.status') IS NOT 'dry_run_filled')
                OR json_extract(r.payload,'$.authorized_submit') OR json_extract(r.payload,'$.submit_clicked')
                OR coalesce(json_extract(r.payload,'$.status'),'') NOT IN (SELECT value FROM json_each(?))
            ))
        """, (scope, search_id, json.dumps(clearable)))]


def clear_found_jobs(store, scope, search_id, confirmed_count):
    """Forget a search's unapplied jobs without rewriting application history."""
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        ids = clearable_ids(db, scope, search_id)
        if len(ids) != confirmed_count:
            raise ValueError('Found jobs changed. Reload to review the new count.')
        selection = dict(scope=scope, search=search_id, ids=json.dumps(ids), stamp=now())
        runs = db.execute("""
            UPDATE runs SET payload=json_set(payload,'$.cleared_at',:stamp)
            WHERE scope=:scope AND json_extract(payload,'$.cleared_at') IS NULL
                AND json_extract(payload,'$.agent')='finder'
                AND coalesce(json_extract(payload,'$.search_id'),'default')=:search
            RETURNING status""", selection)
        if any(row[0] in ('queued', 'running') for row in runs):
            raise ValueError('Wait for the current search to finish, then try again.')
        db.execute("""
            WITH jobs AS (SELECT value AS id FROM json_each(:ids))
            UPDATE runs SET payload=json_set(payload,'$.cleared_at',:stamp),
                status=CASE WHEN status IN ('queued','running') THEN 'interrupted' ELSE status END
            WHERE scope=:scope AND json_extract(payload,'$.cleared_at') IS NULL
                AND json_extract(payload,'$.agent') IN ('apply_deck','draft_answers','writing')
                AND (json_extract(payload,'$.finder_id') IN (SELECT id FROM jobs)
                    OR json_extract(payload,'$.job.id') IN (SELECT 'finder-'||id FROM jobs)
                    OR id IN (SELECT json_extract(payload,'$.draft_run_id') FROM runs
                        WHERE scope=:scope AND json_extract(payload,'$.agent')='draft_answers'
                        AND json_extract(payload,'$.finder_id') IN (SELECT id FROM jobs)))""", selection)
        db.execute("DELETE FROM records WHERE scope=? AND kind='settings' AND id=?",
                   (scope, setting_key('finder_pool', search_id)))
        db.execute("""DELETE FROM records WHERE scope=:scope AND kind='apply_card'
            AND id IN (SELECT 'finder-'||value FROM json_each(:ids))""", selection)
        db.execute("""DELETE FROM weekly_picks WHERE scope=:scope
            AND finder_id IN (SELECT value FROM json_each(:ids))""", selection)
        db.execute("""DELETE FROM finder_jobs WHERE scope=:scope AND search_id=:search
            AND id IN (SELECT value FROM json_each(:ids))""", selection)
        return len(ids)


def search_cards(db, scope, search_id):
    rows = db.execute("""SELECT r.id,r.payload,r.created_at FROM records r
        LEFT JOIN finder_jobs f ON f.scope=r.scope AND f.id=json_extract(r.payload,'$.finder_id')
        WHERE r.scope=? AND r.kind='apply_card' AND coalesce(f.search_id,'default')=?
        ORDER BY r.created_at DESC""", (scope, search_id))
    return [{'id': row['id'], **json.loads(row['payload']), 'created_at': row['created_at']} for row in rows]


def transition(db, scope, card, status, **changes):
    stamp = now()
    card.pop('handoff', None)
    card.pop('focus_requested', None)
    card.update(status=status, updated_at=stamp, version=card.get('version', 0) + 1, **changes)
    key = app_id(card['finder_id'])
    _write(db, scope, KIND, key, card, stamp)
    db.execute("DELETE FROM deck_reviews WHERE scope=? AND finder_id=?", (scope, card['finder_id']))
    prior = db.execute("SELECT payload FROM records WHERE scope=? AND kind='application' AND id=?", (scope, key)).fetchone()
    record = json.loads(prior[0]) if prior else {'events': []}
    event = dict(id=ident(), status=status, occurred_at=stamp, note=card.get('reason', ''),
                 origin='browser_confirmation' if status == 'submitted' else 'apply_deck', evidence=changes.get('evidence'))
    record.update(job_id=key, job=card['job'], url=card['job'].get('employer_url') or card['job']['url'],
                  ats=card['job'].get('ats'), status=status, version=card['version'], updated_at=stamp,
                  accepted_at=card.get('accepted_at'), cost_usd=card.get('cost_usd', 0),
                  screenshot=card.get('screenshot'), events=[*record['events'], event])
    if 'authorized_submit' in card:
        record['authorized_submit'] = card['authorized_submit']
    if card.get('workday_draft_id'):
        record['workday_draft_id'] = card['workday_draft_id']
    if status == 'submitted':
        record['submitted_at'] = stamp
        _write(db, scope, 'pending_voice', key, {}, stamp)
    _write(db, scope, 'application', key, record, stamp)


def queue(db, scope, job_id, stage, offline, *, priority=True):
    rid = ident()
    payload = dict(agent='apply_deck', stage=stage, finder_id=job_id, offline=offline, priority=priority)
    db.execute('INSERT INTO runs VALUES (?,?,?,?,?)', (rid, scope, 'queued', json.dumps(payload), now()))
    return rid


def require_review_label(db, scope, job_id):
    row = db.execute("SELECT json_extract(payload, '$.label') FROM records WHERE scope=? AND kind=? AND id=?",
                     (scope, LABEL_KIND, str(job_id))).fetchone()
    if row and row[0] == 'no':
        raise ValueError('This Finder job has a No evaluation label.')


def legacy_workday_draft(card):
    if card['job'].get('ats') != 'workday' or card.get('authorized_submit'):
        return False
    if card.get('workday_on_approval'):
        return (card['status'] == 'needs_manual' and not card.get('accepted_at')
                and card.get('reason') == 'Prepare stopped (HTTPStatusError).')
    return (
                card['status'] in ('unsupported', 'ready', 'needs_you', 'needs_input', 'dry_run_filled') or
                card['status'] == 'needs_manual' and (not card.get('accepted_at') or card.get('authorized_submit') is False))


def submission_identity(url):
    posting = parse_deck_posting(url)
    if not posting:
        return None
    if posting.ats == 'workday':
        req = posting.job_id.rsplit('/', 1)[-1].rsplit('_', 1)[-1]
        return posting.ats, posting.host.split('.')[0], req
    if posting.ats in ('jobvite', 'workable'):
        return f'https://{posting.host}/{posting.job_id}'
    return posting.apply_url


def retryable_card(card, tracked):
    if card['status'] == 'unsupported':
        posting = parse_deck_posting(card['job'].get('employer_url'))
        return bool(posting and uses_dom(posting.ats) and not card.get('offline')
                    and tracked.get('status') in (None, 'unsupported')
                    and not any(row.get(key) for row in (card, tracked)
                                for key in ('accepted_at', 'authorized_submit', 'submit_clicked', 'submitted_at')))
    return (card['status'] == 'needs_manual' and not card.get('submit_clicked') and not tracked.get('submitted_at')
            and tracked.get('status') in (None, 'needs_manual')
            and (not card.get('accepted_at') and not card.get('authorized_submit')
                 or card.get('authorized_submit') is False
                 or card.get('submit_clicked') is False))


def check_prior_attempt(db, scope, card, *, retrying=False):
    identity = submission_identity(card['job'].get('employer_url') or card['job'].get('url'))
    rows = db.execute("""SELECT id,payload FROM records WHERE scope=? AND kind='application'
        AND (json_extract(payload,'$.submitted_at') IS NOT NULL OR json_extract(payload,'$.status')
        IN ('submitted','applied','interview','offer','accepted','filling','awaiting_answer',
            'awaiting_verification','captcha_pending','verification_pending','submission_unconfirmed','needs_manual'))""", (scope,))
    for key, payload in rows:
        if retrying and key == app_id(card['finder_id']):
            continue
        record = json.loads(payload)
        if not record.get('submitted_at') and record.get('status') in (
                *ACTIVE_FILL, 'needs_manual'):
            authorized = record.get('authorized_submit')
            if authorized is None:
                old = db.execute("SELECT json_extract(payload,'$.authorized_submit') FROM records WHERE scope=? AND kind=? AND id=?",
                                 (scope, KIND, key)).fetchone()
                authorized = old[0] if old and old[0] is not None else bool(record.get('accepted_at'))
            if not authorized:
                continue
        job = record.get('job') or {}
        prior = submission_identity(job.get('employer_url') or record.get('url') or job.get('url'))
        same_draft = (card.get('workday_draft_id') and record.get('workday_draft_id') == card['workday_draft_id']
                      and isinstance(identity, tuple) and isinstance(prior, tuple) and identity[:2] == prior[:2])
        if key == app_id(card['finder_id']) or (identity and identity == prior) or same_draft:
            raise ValueError('This application already has a submission or an unresolved attempt.')


class WeeklyLimit(ValueError):
    pass


def enqueue_prep(store, scope, job_id, *, offline=False, from_finder=False, note=None, refresh=False,
                 from_review=False, retry=False, recover_version=None, monday=None, clock=None, weekly=None):
    with (weekly.db if weekly else store.db()) as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM finder_jobs WHERE scope=? AND id=?', (scope, job_id)).fetchone()
        search_id = row['search_id'] if row else DEFAULT_SEARCH
        existing = db.execute('SELECT payload FROM records WHERE scope=? AND kind=? AND id=?',
                              (scope, KIND, app_id(job_id))).fetchone()
        current = json.loads(existing[0]) if existing else None
        if monday is not None or weekly:
            if existing or not row or row['feedback'] == 'no':
                raise ValueError('Job already prepared or unavailable.')
            weekly = weekly or WeeklyHistory(db, scope, search_id)
            delivery_keys = weekly.check(row)
        upgrade = bool(from_review and current and legacy_workday_draft(current))
        if retry:
            tracked = db.execute("SELECT payload FROM records WHERE scope=? AND kind='application' AND id=?",
                                 (scope, app_id(job_id))).fetchone()
            attempted = db.execute("SELECT 1 FROM records WHERE scope=? AND kind='submission_attempt' AND id=?",
                                   (scope, app_id(job_id))).fetchone()
            record = json.loads(tracked[0]) if tracked else {}
            if not current or attempted or not (upgrade or retryable_card(current, record)):
                raise ValueError('Only interrupted or failed preparations can be retried.')
            if recover_version is not None and (current['version'] != recover_version or record.get('authorized_submit')
                                                or record.get('submit_clicked')):
                raise ValueError('Application changed during recovery.')
            offline = current.get('offline', False)
        # Finder's backlog cap can archive a previously approved dry run. Restore
        # only positive feedback when upgrading it. A user skip remains a skip.
        restore = (upgrade and row and row['status'] == 'skipped' and row['feedback'] == 'yes'
                   and current['status'] == 'dry_run_filled')
        if not row or (row['status'] not in ('new', 'saved') and not restore) or job_id in rejected_ids(db, scope, search_id):
            raise ValueError('Choose an active Finder job.')
        if from_review or not existing:
            require_review_label(db, scope, job_id)
        if restore or not from_review:
            db.execute("UPDATE finder_jobs SET status='saved',feedback='yes',feedback_at=coalesce(feedback_at,?),note=coalesce(?,note) WHERE scope=? AND id=?",
                       (now(), note, scope, job_id))
        if existing:
            if from_review and from_finder and not upgrade:
                raise ValueError('Preparation already queued.')
            if refresh:
                tracked = db.execute("SELECT payload FROM records WHERE scope=? AND kind='application' AND id=?",
                                     (scope,app_id(job_id))).fetchone()
                record = json.loads(tracked[0]) if tracked else {}
                if (submit_enabled() or current.get('authorized_submit') or
                        record.get('submitted_at') or record.get('status') not in (None, current['status']) or
                        current['status'] not in ('ready','needs_you','needs_manual','dry_run_filled') and not
                        (current['status'] == 'unsupported' and current['job'].get('ats') == 'workday')):
                    raise ValueError('Only reviewable cards and finished dry-run attempts can be refreshed.')
            elif not retry and not upgrade and (from_finder or current['status'] != 'needs_manual' or current.get('accepted_at')):
                if not from_review and current['status'] == 'preparing':
                    db.execute("UPDATE runs SET payload=json_set(payload,'$.priority',1) WHERE id=? AND status='queued'",
                               (current['prep_run_id'],))
                return current
        job = json.loads(row['posting'])
        if (existing and upgrade) or submission_identity(job.get('employer_url') or job.get('url')):
            check_prior_attempt(db, scope, {'finder_id': job_id, 'job': job}, retrying=retry and not upgrade)
        assessment = json.loads(row['assessment'] or '{}')
        job.update({k: assessment[k] for k in ('salary','employment_type') if not job.get(k) and assessment.get(k)})
        job.update(overall=row['overall'], band=verdict_band(row['overall']) if row['overall'] is not None else None)
        if not existing and not offline:
            today = (clock or chicago_today)()
            current_week = week_start(today)
            if monday is not None and monday != current_week:
                raise WeeklyLimit('Preparation week changed.')
            monday = current_week
            used = weekly_ids(db, scope, monday, search_id)
            if job_id in used:
                raise ValueError('Preparation already queued.')
            target = weekly_target(db, scope, search_id)
            if daily_capacity_used(db, scope, target, today, search_id):
                raise WeeklyLimit('Daily preparation limit reached.')
            if len(used) >= target['limit']:
                raise WeeklyLimit('Weekly preparation limit reached.')
            db.execute('INSERT INTO weekly_picks VALUES (?,?,?)', (scope, monday, job_id))
        card = current if existing else {}
        if existing and upgrade:
            card = {k:current[k] for k in ('version','cost_usd') if k in current}
        restore_form = recover_version is not None and legacy_failure(card) == 'restore'
        if refresh and card.get('workday_draft_only') and card['status'] == 'dry_run_filled':
            # A new dry run starts at the posting. Only an interrupted run resumes the old wizard.
            card.pop('workday_draft_id', None)
            card.pop('workday_step', None)
        if retry or refresh:
            card.update(accepted_at=None, apply_run_id=None, authorized_submit=False, automatic=False,
                        submit_clicked=None, screenshot=None, readback=[], workday_draft_only=False)
            for key in ('captcha', 'security_code', 'evidence', 'deferred_at', 'retry_at', 'attachment_mode'):
                card.pop(key, None)
        if restore_form:
            if not web_fill_supported(job, card.get('form') or {}, card.get('answers')):
                raise ValueError('The saved form no longer matches the posting.')
            form = normalize_prepared_card(card)
            blanks = missing(form, card['answers'])
            transition(db, scope, card, 'needs_you' if blanks else 'ready', missing=blanks, reason='')
            return card
        rid = queue(db, scope, job_id, 'prepare', offline, priority=not from_review)
        if any(card.get('job', {}).get(k) != job.get(k) for k in ('company', 'title', 'description', 'location')):
            card.pop('answer_draft_version', None)
        card.update(finder_id=job_id, job=job, prep_run_id=rid, offline=offline)
        if job.get('ats') == 'workday':
            card['workday_on_approval'] = True
        transition(db, scope, card, 'preparing', reason='')
        if weekly:
            weekly.keys.update(delivery_keys)
        return card


def save_pdf(store, content, name='cover-letter.pdf'):
    digest = hashlib.sha256(content).hexdigest()
    path = private_apply_path(store, 'apply-documents', digest, name)
    folder = path.parent
    folder.mkdir(parents=True, exist_ok=True)
    temp = folder / ident()
    temp.write_bytes(content)
    temp.replace(path)
    return str(path)


def eligibility_handoffs(form, answers):
    if not uses_dom(form.ats):
        return []
    return [field.id for field in form.fields if field.required and
            (field.type in ('single_select', 'multi_select') or field.raw_type in ('combobox', 'listbox')) and
            not answers[field.id]['value'] and eligibility_question(field)]


def missing(form, answers):
    present = {f.id for f in form.fields if (value := answers[f.id]['value'])
               and (f.type != 'date' or valid_value(f, value))
               and not (status_dates(f) and normalize(value).rstrip('.,') in
                        ('united states (citizen)', 'united states (permanent resident)'))}
    return [sorted(g) for g in required_groups(form.fields) if not g & present]


def reconcile_form(form, fresh, answers):
    """Keep only reviewed answers, and leave every new control blank."""
    keep_preceding = {f.id for f in form.fields if answers[f.id]['value'] and
                      (adjacent_follow_up(f) or visa_details_follow_up(f) and
                       answers[f.id]['source'] == 'derived follow-up')}
    bound = reviewed_form(form, normalize_deck_form(fresh), keep_preceding=keep_preceding, allow_new_required=True)
    if bound is None:
        return None
    retained = {f.id for f in bound.fields if f.file_upload}
    if any(f.file_upload and answers[f.id]['value'] and f.id not in retained for f in form.fields):
        return None
    prior = {f.id: f for f in form.fields}
    values = {}
    added_required = False
    for field in bound.fields:
        old = prior.get(field.id)
        if old and old.required == field.required:
            values[field.id] = answers[field.id]
            continue
        required = field.required and field.type != 'hidden'
        added_required |= required
        values[field.id] = Answer(needs_review=required, reason='Added by the employer since review.').model_dump()
    return bound, values, added_required


def form_changes(form, answers):
    return dict(form=form.model_dump(), answers=answers, missing=missing(form, answers),
                letter_field_ids=[field.id for field in form.fields if writable_letter(field)])


def answer_snapshot(answers):
    values = {key: answer['value'] for key, answer in answers.items()}
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


SAMPLE_FILES = {'writing_sample': 'writing-sample.pdf', 'work_sample': 'selected-projects.pdf'}


def review_snapshot(card):
    samples = [a['reason'] for a in card['answers'].values() if isinstance(a.get('value'), str) and a['value'] in SAMPLE_FILES]
    return digest(answer_snapshot(card['answers']), card.get('letter'), card.get('letter_revision'), *samples)


def reconcile_employer(card, board=None):
    """Prefer a self-identified board name over an uncorroborated directory expansion."""
    job = card['job']
    company = job['company']
    board = board or (card.get('form') or {}).get('board', '')
    text = job.get('description') or ''
    if (not board or not company.casefold().startswith(board.casefold() + ' ')
            or company.casefold() in text.casefold() or job.get('posting_flag')):
        return
    brand = re.escape(board)
    match = re.search(rf'\bat ({brand})(?=[,!?]|[’\']s\b)', text, re.I)
    if not match or not re.search(rf'\b{brand} (?:is|does|will|has)\b', text, re.I):
        return
    job['company'] = match[1]
    if card.get('letter_mode') or keeps_card_letter(card) or not card.get('letter'):
        return
    card['letter'] = card['letter'].replace(company, match[1])
    for key in ('files', 'hashes'):
        card.get(key, {}).pop('cover_letter', None)
    for answer in (card.get('answers') or {}).values():
        if answer['source'] == 'letter template' and answer['value'] and answer['value'] != 'cover_letter':
            answer['value'] = card['letter']


def refresh_review_letter(card, job, form, profile, template, policy):
    explicit = policy.mode != 'legacy'
    fields = [field for field in form.fields if writable_letter(field)]
    if explicit:
        letter, flags = policy.render(job), []
    elif template is None:
        return
    elif keeps_card_letter(card):
        letter, flags = card['letter'], []
    else:
        letter, flags = render_letter(template, job, profile, fields)
    changed = policy.revision != card.get('letter_revision')
    if changed or card.get('letter') != letter:
        for key in ('files', 'hashes'):
            card.get(key, {}).pop('cover_letter', None)
    card.update(letter=letter, letter_needs_review=bool(flags), letter_field_ids=[f.id for f in fields],
                letter_mode=policy.mode if explicit else None, letter_revision=policy.revision,
                flags=[flag for flag in card.get('flags', []) if not flag.startswith('Cover letter')] + flags)
    if explicit:
        card['letter_edited'] = False
    for field in fields:
        if not changed and card['answers'][field.id].get('source') == 'job_answer':
            continue
        if explicit:
            answer = selected_letter_answer(policy, field, letter)
        else:
            value = ('cover_letter' if field.file_upload else letter) if letter else None
            answer = standard(value, 'Candidate cover letter template.', 'letter template')
            answer.needs_review = bool(flags)
        card['answers'][field.id] = answer.model_dump()


def prepared_letter(store, card, job, form, profile, policy, answers, flags):
    prepared = dict(answers=answers, flags=flags, letter=card.get('letter', ''),
                    letter_revision=card.get('letter_revision'), letter_edited=keeps_card_letter(card))
    template = resolved_template(template_path(store), profile) if policy.mode == 'legacy' else None
    refresh_review_letter(prepared, job, form, profile, template, policy)
    return prepared


def normalize_deck_form(form):
    if form.ats == 'ashby':
        fields = ashby_education_fields(form.fields)
        if fields != form.fields:
            return form.model_copy(update={'fields': fields})
    return normalize_hosted_form(form)


def normalize_prepared_card(card):
    form = ApplicationForm.model_validate(card['form'])
    normalized = normalize_deck_form(form)
    if normalized is not form:
        prior = card['answers']
        card['form'] = normalized.model_dump()
        card['answers'] = {f.id: prior.get(f.id) or Answer().model_dump() for f in normalized.fields}
        if form.ats == 'greenhouse' and any(f.id == 'location' and f.control_id == 'candidate-location'
                                            for f in normalized.fields):
            if (city := prior.get('candidate-location', {})).get('source') == 'job_answer':
                location = card['answers']['location']
                if location.get('source') != 'job_answer':
                    card['answers']['location'] = city
                elif location.get('value') != city.get('value'):
                    card['answers']['location'] = Answer(source='job_answer',
                        reason='Two saved answers for this employer’s location control differ. Confirm your location.').model_dump()
    return normalized


def review_profile(store, scope):
    try:
        profile, _, cfg = load_profile(store, scope)
    except (OSError, ValidationError):
        return None  # Prepared cards remain reviewable while the profile is unavailable.
    rows = profile_facts(store, scope)
    facts = deck_evidence(rows, profile, store, scope)
    projected = project_application(rows)
    facts['disclosures'] = {**cfg.eeo, **projected['eeo']}
    profile['answer_preferences'] = {**cfg.answer_preferences, **projected['answer_preferences']}
    if profile['answer_preferences'].get('agree_acknowledgements') is False:
        cfg.confirm_policy_reading = False
    blocked = {r['key'] for r in rows if r['status'] == 'conflict'}
    facts['rule_rows'] = [r for r in rows if r['key'] not in blocked and usable(r)
                          and r['key'].startswith(('experience.', 'skills.', 'education.'))]
    config = settings(store.app_path.parent)
    facts['draft_required'] = (profile['answer_preferences'].get('draft_unverified', True)
                               and readiness(values=config, model_key='CAREER_COVER_MODEL')['ready'])
    if provider := answer_provider(config):
        facts['provider'] = provider
        facts['sheet'] = fact_sheet(store, scope)
    return profile, cfg, facts


def apply_answer_rules(form, job, answers, candidate, applied):
    if not candidate or job.get('posting_flag'):
        return
    profile, cfg, evidence = candidate
    profile = dict(profile, eeo=evidence['disclosures'])
    preferences = profile['answer_preferences']
    rows = evidence['rule_rows']
    country = eligibility_country(form, job)
    today = chicago_today()
    for field in form.fields:
        if field.type in ('hidden', 'unsupported', 'file') or field.file_upload or field.alternative_group:
            continue
        answer = answers[field.id]
        source = answer['source']
        survey_default = source == 'job_answer' and answer['reason'] == 'Required survey decline option.'
        if source in ('letter preference', 'answer memory', 'saved_answer', 'confirmed_equivalent', 'profile.response'):
            continue
        if survey_default:
            answer.update(source='survey decline', needs_review=True)
        if source == 'job_answer' and not survey_default:
            continue
        if (form.ats == 'lever' and field.survey and field.type == 'text' and not field.required
                and field.name != field.id and field.name in answers):
            if source == 'profile.interview':
                answers[field.id] = Answer(needs_review=False, reason='Only used with the custom option.').model_dump()
            continue
        if outside_applicant_section(field):
            continue
        kind = category(field)
        rule = CATALOG[kind]
        if source == 'standard answer' and answer['value'] and kind == 'travel':
            continue
        if cfg and not cfg.confirm_policy_reading and policy_read_confirmation(field):
            continue
        if rule.setting and preferences.get(rule.setting) is False:
            continue
        if (kind == 'salary' and source in ('', 'draft unavailable', 'required draft', 'review draft', 'salary proposal')
                and (proposal := monthly_salary(field, profile.get('salary_expectation')))):
            answers[field.id] = proposal.model_dump()
            continue
        if automatic_salary(answer) and answer['value'] and preferences.get('accept_compensation'):
            answers[field.id] = dict(answer, source='standing rule', needs_review=False)
            continue
        if (source in ('experience draft', 'profile.experience_years') and answer['value']
                and answer.get('evidence') and preferences.get('draft_unverified')):
            answers[field.id] = dict(answer, source='review draft', needs_review=True)
            continue
        preference = kind in ('workplace', 'schedule', 'travel', 'compensation', 'acknowledgement', 'consent',
                              'prior_employment', 'referral', 'family', 'applied', 'ties', 'conflict')
        if (answer['value'] and not preference and not survey_default and not source.startswith('profile.eeo.') and source not in {
                'choice proposal', 'experience draft', 'work history proposal', 'survey decline',
                'salary proposal', 'acknowledgement proposal', 'workplace proposal', 'source proposal',
                'profile.linkedin_url', 'profile.confirm_policy_reading', 'profile.willing_to_relocate'}):
            continue
        proposal = rule_answer(field, profile, job, rows, today, applied, cfg=cfg,
                               country=country, interview=evidence.get('interview'))
        if not proposal and kind in profile['eeo'] and (survey_default or source == 'survey decline'):
            answers[field.id] = Answer(reason='No offered choice matches your saved disclosure.',
                                       needs_review=field.required).model_dump()
            continue
        if not proposal and not answer['value'] and not field.survey:
            proposal = review_draft(field, profile, rows, today, kind, company=job['company'])
        if proposal and proposal.value:
            if source == 'work history proposal' and answer.get('value') and answer['value'] != proposal.value:
                proposal.reason = 'Your default differs from the work history estimate. ' + answer['reason']
                proposal.evidence = answer.get('evidence', [])
            answers[field.id] = proposal.model_dump()


def attachment_formats(ats, label):
    label = normalize(label)
    if re.search(r'\b(?:r[eé]sum[eé]|cv|transcript|cover letter)\b', label):
        return ['pdf']
    formats = []
    if re.search(r'\b(?:voice|audio)(?: or video)? recording\b', label):
        formats.append('wav')
    if re.search(r'\bvideo\b', label):
        formats.append('mp4')
    if not formats:
        return ['pdf']
    return formats if ats == 'ashby' else []


def draft_attachment(field, card, candidate, ats):
    label = normalize(field.label)
    formats = attachment_formats(ats, label)
    if formats != ['pdf']:
        options = ' or '.join(ext.upper() for ext in formats)
        reason = (f'Attach your recording as {options}. Maximum size is 5 MB.' if formats
                  else 'Attach your recording on the employer form.')
        answer = Answer(source='recording required', reason=reason)
    elif writable_letter(field) and card.get('letter'):
        answer = Answer(value='cover_letter', source='review draft', reason='Review your cover letter for this upload.')
        if field.id not in card.setdefault('letter_field_ids', []):
            card['letter_field_ids'].append(field.id)
    elif re.search(r'\bwritt?ing sample\b', label) and candidate:
        answer = Answer(value='writing_sample', source='review draft', reason=writing_sample(card['job'], candidate))
    elif candidate and re.search(r'\bwork samples?\b', label) and (sample := work_sample(card['job'], candidate)):
        answer = Answer(value='work_sample', source='review draft', reason=sample)
    elif re.fullmatch(r'(?:your |upload )?(?:resume|résumé|cv)', label) and 'resume' in card.get('files', {}):
        answer = Answer(value='resume', source='document', reason='Your saved resume.', needs_review=False)
    else:
        answer = Answer(reason=f'Attach a PDF for “{field.label or "Document"}”.')
    card['answers'][field.id] = answer.model_dump()


def clearance_warning(form, job):
    for field in form.fields:
        if (field.required and re.search(r'\b(?:active|current|valid)\b.{0,40}\b(?:clearance|ts/sci)', field.label, re.I)
                and not re.search(r'\b(?:obtain|willing|eligible|optional|preferred|not required)\b', field.label, re.I)):
            return 'Possible dealbreaker. This form asks about active clearance. Check whether you must already hold it.'
    for clause in re.split(r'[.!?;\n]', job.get('description') or ''):
        if (mandatory(CLEARANCE_REQUIRED, clause)
                and not re.search(r'\b(?:obtain|eligible|eligibility|optional|preferred)\b', clause, re.I)):
            return 'Possible dealbreaker. This job appears to require an active security clearance.'


def complete_review(form, card, job, candidate, applied, *, drafting=False):
    answers = card['answers']
    apply_answer_rules(form, job, answers, candidate, applied)
    if warning := clearance_warning(form, job):
        if warning not in card.setdefault('flags', []):
            card['flags'].append(warning)
    if job.get('posting_flag'):
        return
    preferences = candidate[0].get('answer_preferences', {}) if candidate else {}

    evidence = candidate[2] if candidate else {}
    filled = {field.alternative_group for field in form.fields
              if field.alternative_group and answers[field.id].get('value')}
    for field in form.fields:
        answer = answers[field.id]
        source = answer['source']
        if source != 'job_answer' and biometric(field):
            answers[field.id] = biometric_review(field).model_dump()
            continue
        citations = answer.get('evidence') or evidence.get(source, [])
        imported = any(row.get('source_kind') in ('resume', 'linkedin') for row in citations)
        if field.required and not answer.get('value') and field.type != 'hidden' and field.alternative_group not in filled:
            answer['needs_review'] = True
        if answer.get('value') and source != 'job_answer' and (
                imported or source in ('profile.ai', 'profile.screening', 'profile.confirm_policy_reading', 'standing rule')
                or source == 'profile.experience_years' and 'dated work history' in answer['reason']
                or source in SENSITIVE_PROPOSALS or automatic_salary(answer)
                or source in ('answer memory', 'saved_answer', 'confirmed_equivalent') and category(field) == 'salary'
                or source in ('model draft', 'review draft', CHOICE_PROPOSAL, 'profile.previous_employers')):
            answer['needs_review'] = True
        if field.alternative_group in filled:
            continue
        if source == 'required draft':
            continue
        if (not answer.get('value') and field.type in CHOICE_TYPES and eligibility_question(field)
                and source != 'job_answer' and not field.survey):
            answer['needs_review'] = True
            answer['reason'] = 'We couldn’t match this eligibility question to your profile.'
            continue
        if answer.get('value') or source in ('job_answer', 'letter preference') or outside_applicant_section(field):
            continue
        if field.file_upload or field.type == 'file':
            draft_attachment(field, card, candidate, form.ats)
            if field.alternative_group and answers[field.id]['value']:
                filled.add(field.alternative_group)
            continue
        if (candidate and candidate[1] and not candidate[1].confirm_policy_reading and policy_read_confirmation(field)
                or ashby_education_part(field) or field.type not in ('boolean', 'single_select', 'multi_select')
                or preferences.get(CATALOG[category(field)].setting) is False):
            continue
        proposal = choice_proposal(field, answer, evidence)
        if not proposal and preferences.get('draft_unverified', True):
            proposal = disclosure_fallback(field)
        if proposal and proposal.value:
            answers[field.id] = proposal.model_dump()
            if field.alternative_group:
                filled.add(field.alternative_group)
    if form.ats != 'workday':
        resolve_follow_ups(form, answers, job=job, cfg=candidate[1] if candidate else None)
    answers.update(written_drafts(form, job, answers, candidate, before_writing=drafting))
    for field in form.fields:
        answer = answers[field.id]
        if (not field.required or field.type == 'hidden' or answer.get('value') or field.alternative_group
                or outside_applicant_section(field) or answer.get('source') not in (None, '', 'draft unavailable')):
            continue
        if (candidate and preferences.get('draft_unverified', True)
                and (proposal := required_draft(field, candidate[0], evidence))):
            answers[field.id] = proposal.model_dump()
        elif not answer.get('source') and (prompt := unanswered_prompt(field)):
            answer.update(needs_review=True, reason=prompt)


def record_questions(db, scope, finder_id, prepared):
    fields = prepared['form']['fields']
    answers = prepared['answers']
    outstanding = set(review_question_ids(fields, answers))
    seen = set()
    stamp = now()
    for field in fields:
        answer = answers[field['id']]
        if field['id'] not in outstanding or answer['value']:
            continue
        key = normalize(field['label'])
        if not key or key in seen:
            continue
        seen.add(key)
        prior = db.execute("SELECT payload FROM records WHERE scope=? AND kind='question_bank' AND id=?",
                           (scope, key)).fetchone()
        previous = json.loads(prior[0]) if prior else {}
        options = list(dict.fromkeys(o['label'] for o in field['options'] if o['label']))
        if field['type'] == 'boolean' and not options:
            options = ['Yes', 'No']
        _write(db, scope, 'question_bank', key, dict(
            label=field['label'], type=field['type'], options=options,
            first_seen=previous.get('first_seen', stamp), last_seen=stamp, count=previous.get('count', 0) + 1,
            employer=prepared['job']['company'], finder_id=finder_id), stamp)



def answer_handoff(store, scope, job_id, prompt_id, value):
    """Deliver one reply to the owning worker without saving email content in the card or history."""
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        card = _card(db, scope, job_id)
        prompt = card.get('handoff') or {}
        if not card.get('apply_run_id') or prompt.get('id') != prompt_id:
            raise ValueError('This verification request is no longer active.')
        if prompt['kind'] == 'focus' and card['status'] == 'captcha_pending' and not value:
            card['focus_requested'] = True
            _write(db, scope, KIND, app_id(job_id), card, now())
            return
        if card['status'] != 'awaiting_verification' or prompt['kind'] not in ('code', 'link'):
            raise ValueError('This verification request is no longer active.')
        form = card['form']
        if prompt['kind'] == 'link':
            if not approved_workday_link(value, urlsplit(form['apply_url'])):
                raise ValueError('Paste the Workday activation link for this employer.')
        elif not re.fullmatch(r'[0-9]{6}' if form['ats'] == 'oracle' else r'[a-zA-Z0-9]{4,12}', value):
            raise ValueError('Check the verification code in your email.')
        path = private_apply_path(store, 'private', 'verify-' + prompt_id, 'reply')
        if path.exists() or not path.parent.is_dir() or path.parent.is_junction() or path.parent.parent.is_junction():
            raise ValueError('This verification request is no longer active.')
        atomic_write(path, value)


def browser_events(store, scope, card, form):
    blockers = {}

    @contextmanager
    def verification_prompt(kind, reason):
        prompt = dict(id=ident(), kind=kind)
        folder = private_apply_path(store, 'private', 'verify-' + prompt['id'])
        folder.parent.mkdir(mode=0o700, exist_ok=True)
        if folder.parent.is_junction():
            raise ValueError('Invalid private application path.')
        folder.mkdir(mode=0o700)
        path = folder / 'reply'

        def read(validate):
            current = store.get(scope, KIND, app_id(card['finder_id']))
            if (not current or current.get('apply_run_id') != card['apply_run_id']
                    or current['status'] != 'awaiting_verification' or current.get('handoff') != prompt):
                raise ValueError('The application is no longer active.')
            try:
                with os.fdopen(private_fd(path), encoding='utf-8') as reply:
                    value = validate(reply.read())
                if not value:
                    path.unlink(missing_ok=True)
                return value
            except FileNotFoundError:
                return None

        try:
            report('needs_email_verification', reason=reason, handoff=prompt)
            yield read
        finally:
            try:
                report('verification_closed')
            finally:
                path.unlink(missing_ok=True)
                folder.rmdir()

    def report(note, *, reason='', **metrics):
        if note == 'verification_prompt':
            return verification_prompt(metrics['prompt_kind'], reason)
        if note == 'verification_poll':
            store.event(scope, card['apply_run_id'], note, dict(ats=form.ats, **metrics))
            return
        with store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            current = _card(db, scope, card['finder_id'])
            if current.get('apply_run_id') != card['apply_run_id'] or current['status'] not in (
                    'filling', 'awaiting_verification', 'captcha_pending'):
                raise ValueError('The application is no longer active.')
            if note == 'focus_requested':
                if current['status'] != 'captcha_pending' or not current.pop('focus_requested', False):
                    return False
                _write(db, scope, KIND, app_id(card['finder_id']), current, now())
                return True
            if note == 'preview_open':
                transition(db, scope, current, 'filling', reason=reason)
                return
            if note == 'account_created':
                transition(db, scope, current, current['status'],
                           reason=f"Workday account created ({parse_deck_posting(form.apply_url).host}).")
                return
            if note == 'needs_email_verification':
                if not metrics.get('handoff'):
                    reason = (f'{reason} ' if reason else '') + (
                        'Open the Workday verification email. This application will continue after you verify.')
                blockers['email'] = dict(reason=reason, handoff=metrics.get('handoff'))
            elif note == 'needs_captcha':
                browser = 'Workday' if form.ats == 'workday' else 'employer'
                reason = reason or f'Complete the CAPTCHA in the open {browser} browser. This application resumes automatically.'
                prompt = dict(id=ident(), kind='focus') if metrics.get('can_focus') else None
                blockers['captcha'] = dict(reason=reason, handoff=prompt)
            elif note in ('email_verified', 'verification_closed'):
                blockers.pop('email', None)
            elif note == 'captcha_cleared':
                blockers.pop('captcha', None)
            if 'captcha' in blockers:
                transition(db, scope, current, 'captcha_pending', **blockers['captcha'])
            elif 'email' in blockers:
                transition(db, scope, current, 'awaiting_verification', **blockers['email'])
            else:
                transition(db, scope, current, 'filling', reason='')

    return report


def run_workday(store, scope, card, form, shot):
    browser = fill_workday
    if card.get('offline'):
        from .workday_offline import fixture_fill
        browser = fixture_fill

    def await_answer(page, step, active, fields, answers):
        # The owning thread pumps this same Playwright page while the API edits the card.
        job_id = card['finder_id']
        with store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            current = _card(db, scope, job_id)
            if current['status'] != 'filling' or current['apply_run_id'] != card['apply_run_id']:
                raise ValueError('The application is no longer active.')
            pending = form.model_copy(update={'fields':fields})
            # Keep earlier pages when a conditional question replaces the open card.
            remember_workday_fields(current)
            transition(db, scope, current, 'awaiting_answer', form=pending.model_dump(), answers=answers,
                       files=active['files'], hashes=active['hashes'], deferred_at=now(),
                       workday_step=step,
                       missing=missing(pending, answers), reason=f'Workday is waiting for your answer at {step}.')
            record_questions(db, scope, job_id, current)
        from .workday_dom import STEP
        while True:
            page.wait_for_timeout(500)
            if page.evaluate(STEP) != step:
                raise ValueError('The open Workday page changed before the answer was entered.')
            current = store.get(scope, KIND, app_id(job_id))
            if current['apply_run_id'] != card['apply_run_id'] or current['status'] not in ('awaiting_answer','filling'):
                raise ValueError('The application is no longer active.')
            if current['status'] == 'filling':
                return current
    result = browser(store, scope, card, form, shot, browser_events(store, scope, card, form), await_answer)
    result['screenshot'] = (f"/apply-deck/{card['finder_id']}/screenshot"
                            if result.pop('screenshot_captured') else None)
    return result


def reusable_narrative(card, field, saved, facts):
    if (card.get('answer_draft_version') != ANSWER_DRAFT_VERSION or saved['source'] != 'model draft'
            or not saved.get('needs_review')
            or not model_question(field, card['job'], {}) or not valid_value(field, saved['value'])):
        return False
    refs = saved.get('evidence') or []
    if not refs and not (motivation_question(field, card['job']['company']) and any(
            c.get('target') == field.id and c.get('text') == saved['value'] and not c.get('review_issue')
            and c.get('fact_ids') == [] for c in card.get('citations', []))):
        return False
    quotes = {r['id']: ' '.join(r['quote'].split())[:600] for r in facts}
    return (all(r.get('quote') and quotes.get(r.get('id')) == r['quote'] for r in refs)
            and not narrative_issue(field.label, saved['value'], [r['quote'] for r in refs]))


def restore_preparation(card, form, answers, files, hashes, facts=()):
    if not card.get('form'):
        return
    old = ApplicationForm.model_validate(card['form'])
    if (old.ats, old.apply_url, old.job_id) != (form.ats, form.apply_url, form.job_id):
        return
    prior = {field.id: (i, field) for i, field in enumerate(old.fields)}
    for i, field in enumerate(form.fields):
        saved = card['answers'].get(field.id)
        if not saved or field.id not in prior:
            continue
        index, previous = prior[field.id]
        if not reviewed_form(form.model_copy(update={'fields': [previous]}), form.model_copy(update={'fields': [field]})):
            continue
        if adjacent_follow_up(field) or visa_details_follow_up(field):
            if not i or not index or old.fields[index - 1] != form.fields[i - 1]:
                continue
        if saved['source'] != 'job_answer':
            if (not answers[field.id].get('value') and saved.get('value')
                    and reusable_narrative(card, field, saved, facts)):
                answers[field.id] = saved
            continue
        role = saved['value']
        if field.file_upload and role and role != 'cover_letter':
            digest = card.get('hashes', {}).get(role)
            if digest and (path := card.get('files', {}).get(role)) and Path(path).is_file():
                if hashlib.sha256(Path(path).read_bytes()).hexdigest() != digest:
                    continue
                files[role], hashes[role] = path, digest
            else:
                continue
        answers[field.id] = saved


def remember_workday_fields(card):
    for field in (card.get('form') or {}).get('fields', []):
        key = field['id']
        if (not field.get('section') or not key.startswith(field['section'] + '/')
                or field['type'] in ('hidden', 'unsupported')):
            continue
        if not field['file_upload']:
            card.setdefault('workday_questions', {})[key] = field
        saved = card.setdefault('workday_saved', {})
        saved.pop(key, None)
        answer = card['answers'][key]
        if answer['source'] != 'job_answer' or not answer['value']:
            continue
        retained = dict(field=field, answer=answer)
        role = answer['value']
        if field['file_upload'] and role != 'cover_letter':
            path, digest = card.get('files', {}).get(role), card.get('hashes', {}).get(role)
            if not path or not digest:
                continue
            retained.update(path=path, sha256=digest)
        saved[key] = retained


def prepare_workday_questions(store, scope, card, form, job, profile, cfg):
    from .workday_fields import field_answer, workday_profile

    previous = card.get('form') or {}
    if not card.get('workday_on_approval') or any(previous.get(k) != getattr(form, k)
                                                 for k in ('ats', 'board', 'job_id', 'apply_url')):
        card.update(workday_questions={}, workday_saved={})
        return {}
    remember_workday_fields(card)
    form.fields = [FormField.model_validate(f) for f in card.get('workday_questions', {}).values()]
    if not form.fields:
        return {}
    facts = profile_summary(store, scope)['facts']
    values, _ = draft_answers(store, scope, form, job, profile, {}, cfg, facts)
    profile = workday_profile(profile, form, job, store, scope)
    answers = {}
    for field in form.fields:
        retained = card.get('workday_saved', {}).get(field.id)
        if retained and retained['field'] == field.model_dump():
            answers[field.id] = retained['answer']
        else:
            answers[field.id] = field_answer(
                field, values[field.id], field.section, profile,
                cfg, facts, authorized=False).model_dump()
    return answers


def retain_proposals(answers, proposals):
    for key, proposal in proposals.items():
        if not answers[key].get('value'):
            answers[key] = proposal.model_dump()


def prep(store, scope, card, *, reader=read_deck_form, transport=None):
    job = card['job']
    resolved = Backlog(store, scope).resolve(card['finder_id'], transport=transport)
    if not resolved.get('ats'):
        raise ValueError('Employer redirect unavailable. Retry preparation later.')
    job.update({k: resolved[k] for k in ('employer_url', 'ats')})
    job['salary'] = posting_salary(job) or None
    posting = parse_deck_posting(job['employer_url'])
    if not posting or (card.get('offline') and uses_dom(posting.ats)):
        return 'unsupported', dict(job=job, reason='This posting has no supported application form.')
    policy = get_policy(store, scope)
    if posting.ats == 'workday':
        if card.get('offline'):
            from .workday_offline import posting_response
            transport = httpx.MockTransport(posting_response)
        flags = []
        for delay in (*RETRY_DELAYS, None):
            try:
                info = public_feed(posting.source_url, transport=transport).get('jobPostingInfo') or {}
                break
            except httpx.HTTPStatusError as exc:
                code = exc.response.status_code
                if code == 429:
                    # The hosted posting can still be checked by the approved browser session.
                    info = None
                    flags.append('Workday rate-limited the posting check (HTTP 429). Availability will be checked after Yes.')
                    break
                if code not in TRANSIENT_HTTP:
                    raise ValueError(f'Workday public posting request returned HTTP {code}.') from None
                failure = f'HTTP {code}'
            except httpx.TimeoutException:
                failure = 'a timeout'
            if delay is None:
                raise ValueError(f'Workday public posting check paused after repeated {failure} '
                                 f'({len(RETRY_DELAYS)} retries).')
            sleep(delay)
        if info is not None:
            if info.get('canApply') is False or info.get('isExpired') or not (info.get('title') and info.get('jobDescription')):
                raise ValueError('Workday posting is closed or unavailable.')
            description, flagged = clean_posting(info['jobDescription'])
            job.update(title=info['title'], description=description, posting_flag=flagged,
                       location=info.get('location') or job.get('location'))
        # A resolved Finder alias can point back to a submission still awaiting reconciliation.
        with store.db() as db:
            check_prior_attempt(db, scope, card)
        job.update(ats='workday', verification_url=posting.source_url)
        job['salary'] = posting_salary(job) or None
        # Workday location labels ("Remote (US Only)", "USA - Remote") often do not parse; the posting's
        # requisition country does, and legal answers are per-country.
        info = info or {}
        country = (((info.get('jobRequisitionLocation') or {}).get('country') or {}).get('alpha2Code')
                   or (info.get('country') or {}).get('descriptor') or '')
        parsed = [job['location']] if job['location'] and label_country(job['location']) else []
        form = ApplicationForm(ats=posting.ats, board=posting.board, job_id=posting.job_id, title=job['title'],
                               locations=parsed, country=country, source_url=posting.source_url,
                               apply_url=posting.apply_url, fields=[])
        profile, _, cfg = load_profile(store, scope)
        values = prepare_workday_questions(store, scope, card, form, job, profile, cfg)
        prepared = prepared_letter(store, card, job, form, profile, policy, answers=values, flags=flags)
        return 'ready', dict(job=job, form=form.model_dump(), missing=missing(form, values), files={}, hashes={},
                             workday_questions=card.get('workday_questions', {}),
                             workday_on_approval=True, workday_saved=card.get('workday_saved', {}), **prepared)
    else:
        raw = reader(posting) if card.get('offline') else read_schema(store, scope, posting, reader)
        form = normalize_deck_form(raw)
    if form.apply_url != posting.apply_url or form.job_id != posting.job_id:
        raise ValueError('Employer form identity changed.')
    job['ats'] = form.ats
    reconcile_employer(card, form.board)
    profile, files, cfg = load_profile(store, scope, ats=form.ats)
    walked = {}
    if uses_dom(form.ats) and not account_gate.is_gate(form):
        from .generic_application import survey_application
        from .generic_model import live_model
        candidate = review_profile(store, scope)
        fields, walked = survey_application(
            posting, profile, files, job, profile_facts(store, scope), expected_source=form.source_url,
            model=live_model(store, scope, card.get('prep_run_id')),
            interview=candidate[2].get('interview') if candidate else {})
        form = form.model_copy(update={'fields': fields})
    facts = profile_summary(store, scope)['facts']
    answers, _ = draft_answers(store, scope, form, job, profile,
                               {k: Path(v).name for k, v in files.items()}, cfg, facts)
    prepare_education(posting, form.fields, answers, transport)
    values = {k: a.model_dump() for k, a in answers.items()}
    hashes = {k: hashlib.sha256(Path(v).read_bytes()).hexdigest() for k, v in files.items()}
    restore_preparation(card, form, values, files, hashes, facts)
    prepared = prepared_letter(store, card, job, form, profile, policy, answers=values, flags=form.risk_flags)
    questions = draft_questions(form, dict(job=job, answers=values))
    citations = []
    if questions and (card.get('offline') or not can_draft()):
        _, proposals, citations, _ = write_materials(None, job, facts, questions, include_letter=False)
        values.update({key: proposal.model_dump() for key, proposal in proposals.items()})
    citations.extend(c for c in card.get('citations', [])
                     if (answer := values.get(c.get('target'))) and answer['source'] == 'model draft'
                     and answer is card['answers'].get(c['target'])
                     and answer['value'] == c.get('text') and not c.get('review_issue'))
    retain_proposals(values, walked)
    blanks = missing(form, values)
    return ('needs_you' if blanks else 'ready'), dict(job=job, form=form.model_dump(), files=files,
        hashes=hashes, citations=citations, missing=blanks, **prepared)


def _mp4_boxes(data, name, *children):
    while data:
        size = int.from_bytes(data[:4], 'big')
        if not 8 <= size <= len(data):
            return
        if data[4:8] == name:
            if children:
                yield from _mp4_boxes(data[8:size], *children)
            else:
                yield data[8:size]
        data = data[size:]


def _video_mp4(data):
    if (data[4:8] != b'ftyp' or int.from_bytes(data[:4], 'big') < 16
            or not re.fullmatch(rb'iso[m2-9]|mp4[12]|M4V |avc1', data[8:12])):
        return False
    view = memoryview(data)
    handlers = _mp4_boxes(view, b'moov', b'trak', b'mdia', b'hdlr')
    return any(_mp4_boxes(view, b'mdat')) and any(h[8:12] == b'vide' for h in handlers)


def _wav(data):
    try:
        with wave.open(io.BytesIO(data)) as recording:
            frames = recording.getnframes()
            size = frames * recording.getnchannels() * recording.getsampwidth()
            return (recording.getframerate() > 0 and 0 < size <= len(data)
                    and len(recording.readframes(frames)) == size)
    except (wave.Error, EOFError, RuntimeError):
        return False


def attachment(store, job_id, field_id, content, *, formats=('pdf',)):
    if not formats:
        raise ValueError('Attach your recording on the employer form.')
    validators = {'pdf': lambda raw: raw.startswith(b'%PDF-'), 'wav': _wav, 'mp4': _video_mp4}
    if len(content) > 5_000_000:
        raise ValueError('Choose a file of at most 5 MB.')
    extension = next((ext for ext in formats if validators[ext](content)), None)
    if not extension:
        raise ValueError('Choose a file in ' + ' or '.join(ext.upper() for ext in formats) + ' format.')
    digest = hashlib.sha256(content).hexdigest()
    folder = private_apply_path(store, 'apply-uploads', app_id(job_id), hashlib.sha256(field_id.encode()).hexdigest())
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (digest + '.' + extension)
    temp = folder / ident()
    temp.write_bytes(content)
    temp.replace(path)
    return digest


ANSWER_DRAFT_VERSION = 7


def draft_questions(form, card, candidate=None):
    answers, job = card['answers'], card['job']
    version = card.get('answer_draft_version')
    general = (candidate and candidate[2].get('draft_required') and not card.get('offline')
               and not job.get('posting_flag'))
    pending = set()
    if general:
        preview = dict(card, answers={k: dict(v) for k, v in answers.items()}, flags=[], letter_field_ids=[])
        complete_review(form, preview, job, candidate, False, drafting=True)
        pending = {key for group in missing(form, preview['answers']) for key in group}
    questions = []
    for index, field in enumerate(form.fields):
        answer = answers[field.id]
        if status_dates(field):
            continue
        if general and field.required:
            if (field.id in pending and not field.file_upload and field.type not in ('unsupported', 'file')
                    and field.control_id != 'account-gate' and not outside_applicant_section(field)
                    and answer['source'] not in ('job_answer', 'letter preference', 'required draft')
                    and not (version == ANSWER_DRAFT_VERSION and answer['source'] == 'draft unavailable')
                    and candidate[0]['answer_preferences'].get(CATALOG[category(field)].setting) is not False
                    and not biometric(field) and not clean_posting(field.label + ' ' + field.description)[1]
                    and not prohibits_writing(job.get('description') or '', [field.label, field.description])):
                questions.append(field)
            continue
        if version != ANSWER_DRAFT_VERSION:
            if answer['source'] in ('profile draft', 'review draft', 'draft unavailable'):
                answer = {}
            elif (isinstance(version, int) and version < ANSWER_DRAFT_VERSION and answer['source'] == 'model draft'
                  and answer.get('needs_review') and answer.get('evidence')):
                # Only versioned, unconfirmed machine prose. A saved edit is a job_answer.
                answer = {}
        if not model_question(field, job, answer):
            continue
        if normalize(field.label) == PROJECT_OUTCOME_QUESTION:
            if project_outcome_parent(form, index) not in questions:
                continue
        questions.append(field)
    if candidate and questions and not general:
        local = written_drafts(form, job, answers, candidate, before_writing=True)
        return [field for field in questions if field.id not in local]
    return questions


def answered_fields(form, card, candidate, *, include_drafts=True):
    # Only presence matters here. The final review resolves actual application history.
    answers = dict(card['answers'])
    apply_answer_rules(form, card['job'], answers, candidate, applied=False)
    return {key for key, answer in answers.items() if answer.get('value')
            and (include_drafts or answer['source'] != 'review draft')}


def answer_fact_inputs(form, card, candidate):
    evidence = candidate[2] if candidate else {}
    job = card['job']
    if card.get('offline') or job.get('posting_flag') or not evidence.get('sheet'):
        return [], '', {}
    questions = form_questions(form, job)
    fingerprint = digest('answers-v4', evidence['provider'], evidence['sheet'], questions, card['finder_id'],
                         candidate[0].get('answer_preferences'), chicago_today())
    targets = {}
    if card.get('answer_fact_inputs') != fingerprint:
        answered = answered_fields(form, card, candidate)
        for field in form.fields:
            answer = card['answers'][field.id]
            if (not (field.required and evidence.get('draft_required')) and field.id not in answered
                    and answer['source'] in ('', 'draft unavailable')
                    and factual(field, job)):
                targets[field.id] = field
    pending = []
    for index, question in enumerate(questions):
        if question['id'] not in targets:
            continue
        if index and re.search(r'\b(?:if (?:yes|no|so|you)|previous (?:response|answer)|above|this location)\b',
                               question['label'], re.I):
            previous = questions[index - 1]
            context = dict(label=previous['label'], description=previous['description'])
            question = dict(question, previous_question=context)
        pending.append(question)
    return pending, fingerprint, targets


def obsolete_proposal(field, source, company):
    if field.type in CHOICE_TYPES and source in ('review draft', CHOICE_PROPOSAL, 'model draft'):
        return True
    if source == 'model draft' and sensitive_question(field) and not narrative_question(field, company):
        return True
    return (source in SENSITIVE_PROPOSALS or source in (
        'review draft', CHOICE_PROPOSAL, 'model draft', 'standing rule', 'requirement proposal',
        'profile.ai', 'workplace proposal', 'source proposal')) and eligibility_question(field)


def prepared_review_form(card, job, candidate, memories, *, drafting=None):
    form = normalize_prepared_card(card)
    profile = candidate()
    evidence = profile[2] if profile else {}
    ai = bool(evidence.get('sheet') and not card.get('offline') and not job.get('posting_flag'))
    for field in form.fields:
        answer = card['answers'][field.id]
        if field.file_upload and answer.get('value') and answer['value'].startswith('upload-'):
            path = Path(card['files'].get(answer['value'], ''))
            if path.suffix[1:] not in attachment_formats(form.ats, field.label):
                card['answers'][field.id] = Answer().model_dump()
        elif answer.get('value') and obsolete_proposal(field, answer['source'], job['company']):
            card['answers'][field.id] = Answer().model_dump()
        elif answer.get('source') == 'model draft' and answer.get('needs_review') and answer.get('value'):
            issue = narrative_issue(field.label, answer['value'], [r.get('quote', '') for r in answer.get('evidence', [])])
            if issue:
                card['answers'][field.id] = Answer(reason=issue).model_dump()
    stored = {f.id: f for f in form.fields if card['answers'][f.id]['source'] == 'profile.ai'}
    if stored:
        targets = {uid: field for uid, field in stored.items() if ai and factual(field, job)}
        valid = revalidate_answers(evidence.get('sheet', []), form_questions(form, job),
                                   card['answers'], targets, chicago_today())
        for uid in stored:
            card['answers'][uid] = valid.get(uid, Answer()).model_dump()
    if ai:
        for field in form.fields:
            source = card['answers'][field.id]['source']
            if source in ('candidate memory', 'profile.screening', 'profile.experience_years') and factual(field, job):
                card['answers'][field.id] = Answer().model_dump()
    if form.ats != 'workday':
        refresh_profile_answers(form, job, card['answers'], candidate, memories=memories(), ai=ai)
        writing = readiness(model_key='CAREER_COVER_MODEL')['ready'] if ai or drafting is None else drafting
        if profile and profile[0]['answer_preferences'].get('draft_unverified', True):
            if form.ats == 'greenhouse':
                # Single-line controls silently discard everything after 255 characters.
                long_drafts = [f for f in form.fields if f.raw_type == 'input_text' and f.type == 'text'
                               and (a := card['answers'][f.id]).get('source') == 'model draft'
                               and a.get('needs_review') and len(a.get('value') or '') > 255
                               and model_question(f, job, {})]
                if long_drafts:
                    for key, short in review_examples(job, long_drafts, evidence['experience']).items():
                        if short.evidence and short.value and len(short.value) <= 255:
                            card['answers'][key] = short.model_dump()
            questions = [f for f in form.fields
                         if (answer := card['answers'][f.id]) and not answer.get('value')
                         and (answer['source'] in ('draft unavailable', 'required draft')
                              or not answer['source'] and (card.get('offline') or not writing))
                         and model_question(f, job, {})]
            if questions:
                drafts = review_examples(job, questions, evidence['experience'])
                card['answers'].update({key: draft.model_dump() for key, draft in drafts.items()})
    return form


def draftable_card(card, application=None, *, include_offline=False):
    application = application or {}
    return (card and (include_offline or not card.get('offline')) and not card.get('submitted_at') and card.get('form')
            and card['status'] in ('ready', 'needs_you', 'awaiting_answer', 'needs_manual')
            and not application.get('submitted_at') and application.get('status') in (None, card['status']))


def can_write_drafts(db, scope, card, *, include_offline=False):
    if not card:
        return False
    job_id = card['finder_id']
    if db.execute("SELECT 1 FROM finder_jobs WHERE scope=? AND id=? AND status='skipped'", (scope, job_id)).fetchone():
        return False
    if db.execute("SELECT 1 FROM records WHERE scope=? AND kind=? AND id=? AND json_extract(payload, '$.label')='no'",
                  (scope, LABEL_KIND, str(job_id))).fetchone():
        return False
    row = db.execute("SELECT payload FROM records WHERE scope=? AND kind='application' AND id=?",
                     (scope, app_id(job_id))).fetchone()
    return draftable_card(card, json.loads(row[0]) if row else None, include_offline=include_offline)


DRAFT_ERROR = 'The model could not draft this answer. Enter your own answer.'


def draft_card_answers(store, scope, job_id, *, dry_run=False, retry_failed=False, run_id=None):
    result = dict(draftable=0, drafted=0, unavailable=0)
    if not dry_run:
        if not can_draft():
            return result
        lock_path = private_apply_path(store, 'apply-documents', app_id(job_id), 'answer-draft.lock')
        lock_path.parent.mkdir(parents=True, exist_ok=True)
    with nullcontext() if dry_run else lock_path.open('a', encoding='utf-8') as lock:
        if lock:
            lock_exclusive(lock)
        card = store.get(scope, KIND, app_id(job_id))
        with store.db() as db:
            if not can_write_drafts(db, scope, card):
                return result
        candidate = review_profile(store, scope)
        form = prepared_review_form(card, card['job'], lambda: candidate, lambda: answer_memory(store, scope), drafting=True)
        answers, job = card['answers'], card['job']
        if retry_failed:
            card.pop('answer_fact_inputs', None)
            for answer in answers.values():
                if answer.get('source') == 'draft unavailable' and answer.get('reason') == DRAFT_ERROR:
                    answer['source'] = ''
        questions = draft_questions(form, card, candidate)
        form_inputs, fingerprint, targets = answer_fact_inputs(form, card, candidate)
        field_ids = {f.id for f in questions} | targets.keys()
        result['draftable'] = len(field_ids)
        if dry_run or not field_ids:
            return result
        run_id = run_id or ident()
        unavailable = Answer(source='draft unavailable',
                             reason='The saved facts and posting did not support a draft. Enter your own answer.')
        proposals, citations = {}, []
        try:
            with grounded_run(store, scope, {**job, 'id': card['id']}, answer_snapshot(answers), run_id,
                              result_type='answer_draft', summary='Drafted application answers for review') as call:
                if candidate and candidate[2].get('draft_required'):
                    required = [f for f in questions if f.required]
                    if required:
                        proposals = draft_required(call, required, job, candidate[0], candidate[2], chicago_today())
                        questions = [f for f in questions if not f.required]
                if questions and (not fingerprint or readiness(model_key='CAREER_COVER_MODEL')['ready']):
                    _, drafts, citations, _ = write_materials(
                        call, job, profile_summary(store, scope, interview_examples=True)['facts'], questions,
                        include_letter=False, cache=(store, scope), voice_sample=interview_voice(store, scope),
                        examples=voice_examples(store, scope, questions, job['company']),
                        motivation_ids=[f.id for f in questions if motivation_question(f, job['company'])])
                    proposals.update(drafts)
                elif questions:
                    for field in questions:
                        proposals[field.id] = Answer(source='draft unavailable', reason=DRAFT_ERROR)
                if targets:
                    evidence = candidate[2]
                    try:
                        proposals.update(fill(store, scope, run_id, evidence['provider'], evidence['sheet'],
                                              form_inputs, targets, chicago_today()))
                    except Exception as exc:
                        store.event(scope, run_id, 'answer_fill_error', {'error_type': type(exc).__name__})
                        unavailable = Answer(source='draft unavailable', reason=DRAFT_ERROR)
        except ProviderLimit:
            raise
        except Exception as exc:
            store.event(scope, run_id, 'answer_draft_error', {'error_type': type(exc).__name__})
            unavailable = Answer(source='draft unavailable', reason=DRAFT_ERROR)
        for index, field in enumerate(form.fields):
            if (field.id in proposals and proposals[field.id].source == 'model draft'
                    and (parent := project_outcome_parent(form, index))):
                outcome_facts = {fact['id'] for fact in proposals[field.id].evidence}
                project = proposals.get(parent.id)
                if not project or not outcome_facts.intersection(fact['id'] for fact in project.evidence):
                    proposals.pop(field.id)
        omissions = {row['target']: row['review_issue'] for row in citations
                     if row['target'] not in proposals and row.get('review_issue')}
        updated = {}
        required_ids = {f.id for f in form.fields if f.required}
        for field_id in field_ids:
            answer = proposals.get(field_id, unavailable)
            if field_id in omissions:
                answer = Answer(source='draft unavailable', reason=omissions[field_id][:500] + ' Enter your own answer.')
            if not answer.value and field_id not in required_ids:
                answer = answer.model_copy(update={'needs_review': False})
            updated[field_id] = answer.model_dump()
        cost = store.run_cost(scope, run_id)
        with store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            current = _find_card(db, scope, job_id)
            if not current or current['version'] != card['version'] or not can_write_drafts(db, scope, current):
                return result
            if targets:
                if fact_sheet(store, scope) != candidate[2]['sheet']:
                    return result
                current['answer_fact_inputs'] = fingerprint
            # A provider failure is not an evidence rejection. Leave prior text and its citations intact.
            for key in list(updated):
                prior = current['answers'].get(key, {})
                if (prior.get('source') == 'model draft' and prior.get('value')
                        and updated[key]['reason'] == DRAFT_ERROR):
                    del updated[key]
            current['answers'].update(updated)
            blanks = missing(ApplicationForm.model_validate(current['form']), current['answers'])
            status = current['status']
            if status in ('ready', 'needs_you'):
                status = 'needs_you' if blanks else 'ready'
            prior = [c for c in current.get('citations', []) if c.get('target') not in updated]
            transition(db, scope, current, status, missing=blanks, citations=prior + citations,
                       answer_draft_run_id=run_id, answer_draft_version=ANSWER_DRAFT_VERSION,
                       cost_usd=current.get('cost_usd', 0) + cost['estimated_usd'])
        result['drafted'] = sum(bool(a['value']) for a in updated.values())
        result['unavailable'] = len(updated) - result['drafted']
        return result


def auto_accept_next(store):
    """Only the idle worker schedules approvals. Decide rechecks eligibility under its write lock."""
    with store.db() as db:
        rows = db.execute("""SELECT c.scope, json_extract(c.payload,'$.finder_id') AS finder_id,
            json_extract(c.payload,'$.version') AS version, json_extract(c.payload,'$.offline') AS offline
            FROM records p JOIN records c ON c.scope=p.scope AND c.kind='apply_card'
            WHERE p.kind='settings' AND p.id='apply_policy'
            AND json_extract(p.payload,'$.autonomy_level') IN ('auto_ready','auto_threshold')
            AND json_extract(c.payload,'$.status')='ready'
            ORDER BY json_extract(c.payload,'$.job.overall') DESC, c.created_at""").fetchall()
    capped = set()
    for row in rows:
        if row['scope'] in capped:
            continue
        try:
            decide(store, row['scope'], row['finder_id'], action='accept', version=row['version'],
                   live=submit_enabled() and not row['offline'], automatic=True)
            return True
        except DailyLimit:
            capped.add(row['scope'])
        except (ValueError, OSError):
            continue
    return False


def undo_skip(store, scope, job_id, version, search_id):
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        card = _card(db, scope, job_id)
        previous = card.pop('before_skip', None)
        if not previous or card['version'] != version or card['status'] != 'rejected_by_user':
            raise ValueError('This card has changed. Refresh Review.')
        job = previous['job']
        result = db.execute("""UPDATE finder_jobs SET status=?,feedback=?,feedback_at=?,note=?
            WHERE scope=? AND id=? AND search_id=? AND status='skipped' AND feedback='no'""",
            (job['status'], job['feedback'], job['feedback_at'], job['note'], scope, job_id, search_id))
        if not result.rowcount:
            raise ValueError('This search has changed. Refresh Review.')
        db.execute("""UPDATE profile_facts SET status='superseded',updated_at=?
            WHERE scope=? AND key=? AND source_kind='card_rejection' AND status='active'""",
            (now(), scope, f'preferences.rejection.{job_id}'))
        transition(db, scope, card, previous['status'], reason=previous['reason'])


def _reject(db, scope, job_id, card, waiting, note):
    previous = db.execute('SELECT status,feedback,feedback_at,note FROM finder_jobs WHERE scope=? AND id=?',
                          (scope, job_id)).fetchone()
    if previous and not waiting and previous['status'] in ('saved', 'new'):
        card['before_skip'] = dict(job=dict(previous), status=card['status'], reason=card.get('reason', ''))
    db.execute("UPDATE finder_jobs SET status='skipped',feedback='no',feedback_at=?,note=? WHERE scope=? AND id=?",
               (now(), note, scope, job_id))
    record_feedback(db, scope, job_id, 'card_rejection')
    transition(db, scope, card, 'rejected_by_user', reason=note)
    return card


def _check_acceptance(db, scope, job_id, card, live):
    source = db.execute("SELECT search_id,posting FROM finder_jobs WHERE scope=? AND id=? AND status IN ('new','saved')",
                        (scope, job_id)).fetchone()
    if not source or job_id in rejected_ids(db, scope, source['search_id']):
        raise ValueError('This Finder job is no longer active.')
    posting = json.loads(source['posting'])
    if board_employer(posting['company'], posting.get('description')):
        raise ValueError('This job is listed by an intermediary.')
    draft_only = ((card.get('form') or {}).get('ats') == 'workday' and
                  not card.get('offline') and workday_draft_only_enabled())
    if live or draft_only:
        check_prior_attempt(db, scope, card)
    require_review_label(db, scope, job_id)
    if not web_fill_supported(card['job'], card.get('form') or {}, card.get('answers')):
        raise ValueError('Continue manually on the employer site.')
    if card['form']['ats'] == 'workday':
        if not card.get('workday_on_approval'):
            raise ValueError('Refresh this Workday card before approval.')
        if not live and not draft_only and not card.get('offline'):
            raise ValueError('Enable live submission before approving this Workday application.')
    if live != (submit_enabled() and not card.get('offline')):
        raise ValueError('Submit mode changed. Reload the deck before accepting.')
    return draft_only


def decide(store, scope, job_id, *, action, version, edits=None, letter=None, anyway=False, note='', live=False,
           remember=False, reviewed_answers=None, reviewed_snapshot=None, automatic=False):
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        card = _card(db, scope, job_id)
        if card['version'] != version or card['status'] not in (*REVIEW, 'awaiting_answer'):
            raise ValueError('This card has changed. Reload the deck.')
        reconcile_employer(card)
        waiting = card['status'] == 'awaiting_answer'
        if waiting and action == 'later':
            transition(db, scope, card, 'awaiting_answer', deferred_at=now())
            return card
        if waiting and action not in ('save', 'reject'):
            raise ValueError('This application is already open.')
        if action == 'reject':
            return _reject(db, scope, job_id, card, waiting, note)
        if action not in ('accept','save') or card['status'] == 'unsupported':
            raise ValueError('This card requires a manual application.')
        draft_only = False
        if action == 'accept':
            draft_only = _check_acceptance(db, scope, job_id, card, live)
        if automatic:
            if (card['status'] != 'ready' or card.get('missing') or card.get('letter_needs_review')
                    or card.get('captcha') == 'image_challenge' or card.get('security_code') == 'requested'):
                raise ValueError('This application needs review.')
            require_automatic(store, db, scope, card)
        candidate = review_profile(store, scope)
        memories = answer_memory(store, scope) if card['form']['ats'] != 'workday' else {}
        form = prepared_review_form(card, card['job'], lambda: candidate, lambda: memories)
        fields = {f.id: f for f in form.fields}
        answers = card['answers']
        if automatic and account_gate.is_gate(form):
            raise ValueError('Open this card to start the employer candidate account.')
        if form.ats == 'workday' and automatic:
            account = WorkdayAccount(store.app_path.parent, parse_deck_posting(form.apply_url).host,
                                     candidate[0].get('email') if candidate else None)
            if account.status() not in ('created', 'signed_in'):
                raise ValueError('Sign in to Workday before enabling automatic application.')
        policy = get_policy(store, scope)
        if not waiting:
            profile = candidate[0] if candidate else {}
            path = template_path(store)
            template = resolved_template(path, profile) if policy.mode == 'legacy' and (
                card.get('letter_mode') or candidate and path.is_file()) else None
            refresh_review_letter(card, card['job'], form, profile, template, policy)
        if action == 'accept' or waiting or reviewed_snapshot is not None or reviewed_answers is not None:
            applied = bool(company_tags(company_applications(db, scope), card['job']['company'], job_id))
            complete_review(form, card, card['job'], candidate, applied)
        if reviewed_snapshot is not None and reviewed_snapshot != review_snapshot(card):
            raise ValueError('The prepared answers changed. Review the latest application before approving.')
        letter_fields = [f for f in form.fields if writable_letter(f)]
        review_ids = set(review_question_ids(card['form']['fields'], answers, [f.id for f in letter_fields]))
        if automatic and review_ids:
            raise ValueError('This application has open questions.')
        if reviewed_answers is not None and reviewed_answers != {key: answers[key]['value'] for key in review_ids}:
            raise ValueError('The proposed answers changed. Review the latest answers before approving.')
        open_groups = missing(form, answers)
        if letter is not None and letter != card['letter']:
            if card.get('letter_mode'):
                raise ValueError('Change the cover letter in Settings.')
            card['letter'] = letter.strip()
            card['letter_edited'] = True
            card['letter_needs_review'] = False
            card['flags'] = [flag for flag in card.get('flags', []) if not flag.startswith('Cover letter')]
            card['files'].pop('cover_letter', None)
            card['hashes'].pop('cover_letter', None)
            for f in letter_fields:
                value = ('cover_letter' if f.file_upload else card['letter']) if card['letter'] else None
                answers[f.id] = standard(value, 'Reviewed letter.', 'job_answer').model_dump()
        school_before = next((answers[f.id]['value'] for f in form.fields if ashby_education_part(f) == 'school'), None)
        personal = {f.id for f in form.fields if personal_choice(f)}
        requested_edits = edits or {}
        edits = {}
        for key, value in requested_edits.items():
            f = fields.get(key)
            if not f or f.type in ('hidden','unsupported'):
                raise ValueError('Unknown or unsupported form control.')
            if answers[key]['source'] == 'letter preference' and answers[key]['value']:
                raise ValueError('Change the cover letter in Settings.')
            if value is not None and (not isinstance(value, (str, list)) or
                    isinstance(value, list) and not all(isinstance(v, str) for v in value)):
                raise ValueError('Answers must be text or offered choices.')
            if isinstance(value, list) != (f.type == 'multi_select') and value is not None:
                raise ValueError('Invalid answer type.')
            if isinstance(value, str):
                value = normalize_edit(f, value)
            if value and f.file_upload:
                if not re.fullmatch('[0-9a-f]{64}', value):
                    raise ValueError('Choose a local file for this field.')
                paths = (private_apply_path(store, 'apply-uploads', app_id(job_id),
                                            hashlib.sha256(key.encode()).hexdigest(), value + '.' + ext)
                         for ext in attachment_formats(form.ats, f.label))
                path = next((p for p in paths if p.is_file()), None)
                if path is None:
                    raise ValueError('Selected upload is unavailable.')
                role = 'upload-' + value
                if form.ats == 'greenhouse' and f.name == 'resume' and f.id == 'resume':
                    role = 'resume'
                card['files'][role], card['hashes'][role], value = str(path), value, role
            if f.type == 'boolean' and value and value not in ('Yes','No'):
                raise ValueError('Choose Yes or No.')
            if value and f.type in ('single_select','multi_select') and not (form.ats == 'workday' and f.raw_type == 'prompt'):
                if not set(value if isinstance(value, list) else [value]) <= {o.value for o in f.options}:
                    raise ValueError('Choose an offered option.')
            prior = answers[key]
            if (key not in personal and value and prior['needs_review'] and prior['value'] == value
                    and (reviewed_answers is not None or prior['source'] == 'model draft')):
                continue
            if prior['source'] == 'model draft' and prior['value']:
                card.setdefault('original_drafts', {})[key] = prior['value']
            edits[key] = value
            if value and f.type == 'date' and not valid_value(f, value):
                answers[key] = Answer(value=value, source='job_answer',
                                      reason='Saved your text. Enter a complete date before approving.').model_dump()
            else:
                answers[key] = standard(value or None, JOB_CHOICE, 'job_answer').model_dump()
        if edits and form.ats != 'workday':
            profile, cfg, evidence = candidate or ({}, None, {})
            resolve_selected_sponsorship(form, card['job'], answers, profile, memories, edits=edits)
            reconcile_ashby_education(form, answers, evidence.get('education', []), edits=edits, previous_school=school_before)
            resolve_follow_ups(form, answers, job=card['job'], cfg=cfg)
        if action == 'accept' or waiting:
            for key in personal:
                if explicit_choice(answers[key]):
                    continue
                if fields[key].required:
                    raise ValueError('Choose an answer for this declaration or consent on this application.')
                answers[key] = Answer(reason='Optional consent left blank.').model_dump()
        blanks = missing(form, answers)
        if action == 'accept':
            if not anyway and any(answers[key]['value'] and status_dates(fields[key])
                                  for group in blanks for key in group):
                raise ValueError('Add the date you obtained each citizenship or permanent residence status.')
            if (form.ats in PARTIAL_FILL_ATS and not automatic and reviewed_snapshot and reviewed_answers is not None
                    and blanks and all(group in open_groups or edits.keys() & set(group) for group in blanks)
                    and any(answers[f.id]['value'] for f in form.fields if f.type not in ('hidden', 'unsupported'))):
                live, anyway = False, True
            if live or automatic:
                require_capacity(store, db, scope)
        for field_id, value in edits.items():
            if field_id in personal:
                continue
            field = fields[field_id]
            if fact := reusable_edit(field, value, card['job']):
                _replace(db, scope, {**fact, 'source_kind': 'card_edit',
                                     'source_ref': f'finder-{job_id}/{field_id}'}, now())
            else:
                record_card_edit(db, scope, card, field, value, now())
        approving = action == 'accept' or waiting
        if action == 'accept' and blanks and (live or draft_only or not anyway):
            unresolved = eligibility_handoffs(form, answers)
            if automatic or any(key not in unresolved for group in blanks for key in group):
                raise ValueError('Complete required fields or explicitly accept anyway.')
        company = card['job']['company']
        country = eligibility_country(form, card['job'])
        country_fields = selected_sponsorship_fields(form)
        for f in form.fields:
            if f.id in personal:
                continue
            answer = answers[f.id]
            value = answer['value']
            if approving and f.id in review_ids and answer['source'] == 'profile.interview':
                answers[f.id] = standard(value, 'Reviewed interview answer.', 'job_answer').model_dump()
            if not value or answer['source'] in ('review draft', 'standing rule', 'profile.interview',
                                                 'answer memory', 'profile.previous_employers', 'profile.confirm_policy_reading'):
                continue
            if approving:
                if answer['needs_review']:
                    continue
                if (f.id not in review_ids and answer['source'] != 'job_answer'
                        and not screening_key(f, company)):
                    continue
            elif not remember or f.id not in edits:
                continue
            answer_country = country
            if country_field := country_fields.get(f.id):
                answer_country = selected_sponsorship_country(form, country_field, answers)
                if not answer_country:
                    continue
            remember_answer(db, scope, f, card['job'], value, finder_id=job_id, stamp=now(), country=answer_country,
                            profile=candidate[0] if candidate else None)
        if waiting and blanks:
            raise ValueError('Answer the outstanding questions or leave this card for later.')
        if waiting or form.ats == 'workday' and action == 'accept':
            for key in review_ids - personal:
                if answers[key]['value']:
                    answers[key] = standard(answers[key]['value'], 'Reviewed on this application.',
                                            'job_answer').model_dump()
            if form.ats == 'workday':
                remember_workday_fields(card)
        if action == 'save':
            if waiting:
                transition(db, scope, card, 'filling', missing=[], reason='')
            else:
                transition(db, scope, card, 'needs_you' if blanks else 'ready', missing=blanks)
            return card
        for field in form.fields:
            answer = answers[field.id]
            if field.file_upload and (role := answer['value']) in SAMPLE_FILES:
                data = letter_pdf(answer['reason'])
                card['files'][role] = save_pdf(store, data, SAMPLE_FILES[role])
                card['hashes'][role] = hashlib.sha256(data).hexdigest()
        if any(f.file_upload and answers[f.id]['value'] == 'cover_letter' for f in letter_fields):
            data = policy.pdf(store) if policy.mode in ('blank', 'pdf') else letter_pdf(card['letter'])
            card['files']['cover_letter'] = save_pdf(store, data)
            card['hashes']['cover_letter'] = hashlib.sha256(data).hexdigest()
        db.execute("UPDATE finder_jobs SET status='saved',feedback=?,feedback_at=? WHERE scope=? AND id=? AND status='new'",
                   (None if automatic else 'yes', None if automatic else now(), scope, job_id))
        if not automatic:
            record_feedback(db, scope, job_id, 'card_accept')
        rid = queue(db, scope, job_id, 'fill', card.get('offline', False))
        if draft_only:
            card.update(workday_step=None, screenshot=None, readback=[])
        if form.ats == 'lever':
            # Keep the reviewed disclosure local to this run. Never save a signature as answer memory.
            card['reviewed_disclosure_ids'] = [
                f.id for f in form.fields
                if not automatic and reviewed_snapshot and reviewed_answers is not None and f.id in review_ids
                and f.survey and f.type == 'text' and f.id == f.name
                and (f.name, f.label) in {('eeo[disabilitySignature]', 'Name'), ('eeo[disabilitySignatureDate]', 'Date')}
                and answers[f.id]['source'] == 'review draft' and answers[f.id]['value'] == reviewed_answers[f.id]
            ]
        transition(db, scope, card, 'filling', accepted_at=now(), apply_run_id=rid, missing=blanks,
                   authorized_submit=live and not blanks, workday_draft_only=draft_only, automatic=automatic,
                   submit_clicked=None)
        return card


def execute_deck(store, run, *, reader=read_deck_form, filler=fill_approved, transport=None):
    payload, scope = run['payload'], run['scope']
    card = store.get(scope, KIND, app_id(payload['finder_id']))
    if not card:
        return
    stage = payload['stage']
    if stage == 'prepare' and (card['status'] != 'preparing' or card['prep_run_id'] != run['id']):
        return card
    if stage == 'fill' and (card['status'] != 'filling' or card['apply_run_id'] != run['id']):
        return card
    updates = {}
    shot = None
    if payload.get('offline'):
        from .deck_offline import offline_services
        reader, _, filler = offline_services()
    try:
        if stage == 'prepare':
            status, updates = prep(store, scope, card, reader=reader, transport=transport)
        else:
            require_dispatch(store, scope, card)
            form = ApplicationForm.model_validate(card['form'])
            if any(personal_choice(f) and (f.required or card['answers'][f.id]['value'])
                   and not explicit_choice(card['answers'][f.id]) for f in form.fields):
                raise PolicyBlocked('Review the consent or declaration before continuing.')
            posting = parse_deck_posting(card['job']['employer_url'])
            if not posting or form.apply_url != posting.apply_url or form.ats != posting.ats:
                raise ValueError('Employer identity changed since review.')
            shot = private_apply_path(store, 'submission-receipts', card['apply_run_id'] + '.png')
            blanks = {key for group in card.get('missing') or [] for key in group} if form.ats in PARTIAL_FILL_ATS else set()
            if form.ats == 'workday':
                if not card.get('workday_on_approval'):
                    raise ValueError('This approval belongs to an earlier Workday workflow.')
                updates = run_workday(store, scope, card, form, shot)
            elif account_gate.is_gate(form):
                updates = account_gate.run(store, scope, card, form, shot, browser_events(store, scope, card, form))
            else:
                draft = Draft(answers=card['answers'], **coverage(form.fields, {k for k,a in card['answers'].items() if a['value']}))
                for key in blanks:
                    draft.answers[key].value = None
                changes = {}

                def verify_schema():
                    try:
                        fresh = reader(posting)
                    except PostingClosed:
                        changes.update(status='closed', reason='The employer closed this posting.')
                        return None
                    result = reconcile_form(form, fresh, card['answers'])
                    if result is None:
                        return None
                    current, answers, added_required = result
                    if current != form:
                        changes.update(form_changes(current, answers))
                    if added_required:
                        changes.update(status='needs_you', reason='The employer added required questions. Review them before approving again.')
                        return None
                    draft.answers = {f.id: draft.answers.get(f.id) or Answer.model_validate(answers[f.id])
                                     for f in current.fields}
                    return current

                if form.ats == 'lever' and not card.get('automatic'):
                    for key in card.get('reviewed_disclosure_ids', []):
                        draft.answers[key].source = 'job_answer'
                updates = filler(form, draft, {k: Path(v) for k,v in card['files'].items()}, card['hashes'],
                                 card['job']['company'], shot, authorized=card['authorized_submit'],
                                 verify_schema=verify_schema,
                                 **({'data_dir': store.app_path.parent, 'automatic': card.get('automatic', False),
                                     'event': browser_events(store, scope, card, form),
                                     'before_submit': lambda: require_dispatch(store, scope, card)}
                                    if filler is fill_approved else {}))
                if 'status' not in changes:
                    updates.update(changes)
                elif updates['status'] == 'needs_manual' and updates.get('submit_clicked') is False:
                    updates = dict(**changes, authorized_submit=False, accepted_at=None, apply_run_id=None, automatic=False)
            status = updates.pop('status')
            if (blanks and not card['authorized_submit']
                    and not updates.get('submit_clicked') and status in ('needs_manual', 'dry_run_filled')):
                rows = updates.get('readback', [])
                filled = {r['id'] for r in rows if r['status'] == 'filled'}
                if (filled and not filled & blanks
                        and all(group <= blanks or group & filled for group in required_groups(form.fields))
                        and all(r['status'] in ('filled', 'blank', 'intentionally blank') for r in rows)):
                    status = 'needs_you'
                    updates['reason'] = 'Fill stopped before submission. Answer the remaining questions on this card.'
                elif status == 'dry_run_filled':
                    status = 'needs_manual'
                    updates['reason'] = 'Some answers could not be verified on the employer form.'
            if form.ats != 'workday' and shot.is_file():
                updates['screenshot'] = f"/apply-deck/{card['finder_id']}/screenshot"
    except FormWait as wait:
        attempts = payload.get('limit_attempts', 0) + int(wait.refused)
        board = wait.ats.capitalize()
        if attempts > MAX_RETRIES:
            status = 'needs_manual'
            updates = dict(reason=f'{board} is still limiting requests. Try preparing this application again later.')
        else:
            status = 'preparing'
            updates = dict(retry_at=wait.retry_at, reason=f'{board} is limiting requests. We’ll retry automatically.')
            payload.update(retry_at=wait.retry_at, limit_attempts=attempts)
    except PostingClosed:
        status = 'closed'
        updates = dict(reason='The employer closed this posting.')
    except PolicyBlocked as exc:
        status = 'ready'
        updates = dict(authorized_submit=False, accepted_at=None, apply_run_id=None, automatic=False, reason=str(exc))
    except Exception as exc:
        # Provider/validation errors may contain contact fields and raw request bodies.
        status = 'needs_manual'
        reason = str(exc) if type(exc) is ValueError and len(str(exc)) < 180 else f'{stage.capitalize()} stopped ({type(exc).__name__}).'
        if stage == 'prepare' and isinstance(exc, ValidationError):
            reason = 'We couldn’t read part of the application form. Retry or check the employer’s site.'
        updates = dict(reason=reason)
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        current = _find_card(db, scope, payload['finder_id'])
        if not current:
            return
        if stage == 'prepare':
            if current['status'] != 'preparing' or current['prep_run_id'] != run['id']:
                return current
            if status == 'preparing':
                transition(db, scope, current, status, **updates)
                db.execute("UPDATE runs SET status='queued', payload=? WHERE scope=? AND id=?",
                           (json.dumps(payload), scope, run['id']))
                return current
            if current.pop('retry_at', None):
                updates.setdefault('reason', '')
            if 'form' in updates:
                record_questions(db, scope, current['finder_id'], updates)
            cost = store.run_cost(scope, run['id'])
            updates.update(cost_usd=current.get('cost_usd', 0) + cost['estimated_usd'], held_usd=cost['reserved_usd'])
        if stage == 'fill' and (current.get('apply_run_id') != run['id'] or
                                current['status'] not in ACTIVE_FILL):
            status, updates = current['status'], {}
        else:
            if stage == 'fill':
                if 'workday_questions' in updates:
                    updates['workday_questions'] = {**current.get('workday_questions', {}),
                                                    **updates['workday_questions']}
                save_receipt(db, scope, card, updates, status, shot)
                updates['screenshot_attempt'] = run['id']
                updates.setdefault('screenshot', None)
            transition(db, scope, current, status, **updates)
        run_status = {'needs_manual': 'failed', 'submission_unconfirmed': 'partial'}.get(status, 'completed')
        db.execute("UPDATE runs SET status=?,payload=json_set(payload,'$.summary',?) WHERE scope=? AND id=?",
                   (run_status, status, scope, run['id']))
    if status == 'submitted':
        flush_submissions(store, scope)
    if status in ('ready', 'needs_you') and 'form' in updates:
        projected = cache_prepared_review(store, scope, current['finder_id'])
        if projected.get('draft_pending'):
            from .provider_retry import request_after_prep
            request_after_prep(store, scope, current, priority=False)
    return current


def saved_ids(store, scope, *, include_new=False, run_id=None, as_of=None, search_id=DEFAULT_SEARCH):
    labels = labels_for(store, scope)
    criteria = engine_criteria(saved_settings(store, scope, search_id))
    summary = profile_summary(store, scope)
    profile = ranking_profile(criteria.profile, summary['facts'])
    today = as_of or datetime.now(timezone.utc).date()
    if summary['resume_name']:
        refresh_fit(store, scope, search_id, evidence(store, scope, profile), scored_only=True)
    with store.db() as db:
        visible = visible_job_ids(db, scope, search_id=search_id)
        rows = db.execute("""SELECT id, posting, overall, status FROM finder_jobs f
            WHERE scope=? AND search_id=? AND feedback IS NOT 'no' AND (status='saved' OR (? AND status='new'))
            AND (? IS NULL OR run_id=?)
            AND NOT EXISTS (SELECT 1 FROM records r WHERE r.scope=f.scope AND r.kind=? AND r.id='finder-'||f.id)
            """, (scope, search_id, include_new, run_id, run_id, KIND))
        history = signals(db, scope, today, search_id)
        jobs = []
        for job_id, posting, overall, status in rows:
            if job_id in visible and labels.get(job_id, {}).get('label') != 'no':
                job = dict(json.loads(posting), overall=overall)
                decision, excluded = review_decision(job, criteria, today, profile)
                if status == 'new' and excluded:
                    continue
                job.update(review_score(job, job_id, history, today), rule_rank=decision.rank)
                jobs.append((job_id, job))
    jobs.sort(key=lambda row: review_sort_key(row[1], row[0], today))
    return [job_id for job_id, _ in jobs]


def queue_weekly_jobs(store, scope, *, as_of: date, verify_live):
    return _queue_weekly_jobs(store, scope, as_of, lambda: as_of, verify_live)


def _queue_weekly_jobs(store, scope, today, clock, verify_live, search_id=DEFAULT_SEARCH):
    monday = week_start(clock())
    ids = saved_ids(store, scope, include_new=True, as_of=today, search_id=search_id)
    with store.db() as db:
        used = weekly_ids(db, scope, monday, search_id)
        weekly = WeeklyHistory(db, scope, search_id)
        candidates = weekly.candidates(ids)
        picked = []
        for job_id in ids:
            if job_id not in candidates or not weekly.refresh().isdisjoint(candidates[job_id]):
                continue
            target = weekly_target(db, scope, search_id)
            if len(used) + len(picked) >= target['limit'] or (
                    'daily_limit' in target and daily_capacity_used(db, scope, target, clock(), search_id)):
                break
            try:
                if verify_live(job_id) is not True:
                    continue
            except Exception:
                # Unavailable verification is not evidence of an open posting.
                continue
            try:
                enqueue_prep(store, scope, job_id, from_finder=True, from_review=True, monday=monday,
                             clock=clock, weekly=weekly)
            except WeeklyLimit:
                break
            except ValueError:
                # Another request can prepare, skip or label this job after the snapshot.
                continue
            picked.append(job_id)
    return {'total': len(candidates), 'picked': picked}


def queue_found_jobs(store, scope, *, run_id=None, search_id=DEFAULT_SEARCH):
    from .deck_freshness import posting_live

    enabled = settings()['CAREER_ALLOW_LIVE'] == '1'
    from .finder.criteria import record
    from .finder.probe import is_live

    if run_id:
        search_id = (store.get_run(scope, run_id) or {}).get('search_id', search_id)
    pool = store.get(scope, 'settings', setting_key('finder_pool', search_id))
    unavailable = False
    with httpx.Client(timeout=6, follow_redirects=False) as client:
        def verify_live(job_id):
            nonlocal unavailable
            with store.db() as db:
                row = db.execute('SELECT run_id,route,posting FROM finder_jobs WHERE scope=? AND id=?',
                                 (scope, job_id)).fetchone()
            job = json.loads(row['posting'])
            if row['route'] == 'fixture':
                return run_id is None or row['run_id'] == run_id
            if pool:
                if not enabled:
                    return False
                if run_id and run_id == pool['run_id']:
                    return True
                live = is_live(record({**job, 'url': job.get('employer_url') or job['url']}))
                if live is None:
                    return False
                if live:
                    return True
                remove_unavailable(store, scope, job_id, pool['run_id'], search_id)
                unavailable = True
                return False
            if run_id is not None and row['run_id'] == run_id and job.get('detail_verified') is True:
                return True
            return enabled and posting_live(client, job.get('employer_url') or job['url'])

        # Finder evaluates posting windows in UTC. Only the weekly quota rolls over in Chicago.
        result = _queue_weekly_jobs(store, scope, datetime.now(timezone.utc).date(), chicago_today, verify_live, search_id)
    if unavailable:
        refill(store, scope, search_id=search_id, lost=True)
    return result


def save_finder_job(backlog, job_id, note):
    from .provider_retry import request_after_prep

    store, scope = backlog.store, backlog.scope
    backlog.mark(job_id, 'yes', note, 'saved', backlog_only=True)
    card = store.get(scope, KIND, app_id(job_id))
    if not card:
        if job_id not in queue_found_jobs(store, scope, search_id=backlog.search_id)['picked']:
            return
        card = store.get(scope, KIND, app_id(job_id))
    if not card or card['status'] != 'preparing' or card.get('answers') or card.get('offline'):
        return
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        # Historical runs consume capacity but do not authorize a new draft.
        if not db.execute("SELECT 1 FROM weekly_picks WHERE scope=? AND monday=? AND finder_id=?",
                          (scope, week_start(chicago_today()), job_id)).fetchone():
            return
        # Keep the relative order of queued preparations when promoting a Yes.
        db.execute("""UPDATE runs SET payload=json_set(payload,'$.priority',1)
                      WHERE scope=? AND id=? AND status='queued' AND id=(
                          SELECT id FROM runs WHERE scope=? AND status='queued'
                          AND json_extract(payload,'$.agent')='apply_deck'
                          AND json_extract(payload,'$.stage')='prepare'
                          ORDER BY created_at,id LIMIT 1)""", (scope, card['prep_run_id'], scope))
    request_after_prep(store, scope, card)


def digest(*inputs):
    return hashlib.sha256(json.dumps(inputs, default=str, sort_keys=True).encode()).hexdigest()


def can_draft():
    return bool(answer_provider()) or readiness(model_key='CAREER_COVER_MODEL')['ready']


def project_reviews(store, scope, cards, criteria, assessments, applications):
    @cache
    def candidate():
        return review_profile(store, scope)

    @cache
    def memories():
        return answer_memory(store, scope)

    @cache
    def resume_name(filename, checksum):
        document = store.get(scope, 'document', Path(filename).stem) or {}
        original = document.get('original_file') or {}
        if checksum and original.get('sha256') == checksum and original.get('storage_key') == filename:
            return document.get('name')

    drafting = can_draft()
    policy = get_policy(store, scope)

    @cache
    def template(restore=False):
        profile = candidate()
        path = template_path(store)
        if policy.mode == 'legacy' and (restore or profile and path.is_file()):
            return resolved_template(path, profile[0] if profile else {})

    @cache
    def shared_inputs():
        profile = candidate()
        supplied = profile[1].model_dump(exclude_unset=True) if profile else None
        return digest('review-ai-facts-v7', 'recording-formats', ANSWER_DRAFT_VERSION, date.today(), profile, supplied, memories(),
                      template(), policy.revision, criteria.locations, drafting, submit_enabled())

    with store.db() as db:
        history = company_applications(db, scope)
        query = 'SELECT finder_id, fingerprint, payload FROM deck_reviews WHERE scope=?'
        if len(cards) == 1:
            rows = db.execute(query + ' AND finder_id=?', (scope, cards[0]['finder_id']))
        else:
            rows = db.execute(query, (scope,))
        cached = {row['finder_id']: row for row in rows}
    updates = []
    for index, card in enumerate(cards):
        job_id = card['finder_id']
        eligible = bool(draftable_card(card, applications.get(card['id'])))
        fingerprint = None
        if card['status'] in REVIEW:
            reconcile_employer(card)
        applied = bool(company_tags(history, card['job']['company'], job_id))
        if card['status'] in ('ready', 'needs_you', 'awaiting_answer') or (card['status'] == 'needs_manual' and eligible):
            fingerprint = digest('applicant-prompts-v22-personal-pay', shared_inputs(), card, applied, eligible, assessments.get(job_id))
            if job_id in cached and cached[job_id]['fingerprint'] == fingerprint:
                cards[index] = json.loads(cached[job_id]['payload'])
                continue
        job = card['job']
        if (card['status'] == 'verification_pending' and job.get('ats') == 'greenhouse'
                and card.get('reason') == 'Employer emailed a security code; not submitted.'):
            card['reason'] = EMAIL_VERIFICATION_REASON
        card['job'] = {k:job.get(k) for k in ('company','company_type','company_size','title','location','url','employer_url','ats',
                                               'score','overall','rank_score','rank_reason','band','employment_type','salary','remote_status','posted_at')}
        card['job']['posting_level'] = asdict(posting_level(job))
        form_to_review = None
        if card['status'] == 'needs_manual' and eligible and drafting:
            form = prepared_review_form(card, job, candidate, memories, drafting=drafting)
            draft_card = {**card, 'job': job}
            if draft_questions(form, draft_card, candidate()) or answer_fact_inputs(form, draft_card, candidate())[2]:
                card['draft_pending'] = True
        if card['status'] in ('ready','needs_you','awaiting_answer'):
            form_to_review = card.get('form') or {}
            card['job']['description'] = job.get('description')
            card['job']['location'], card['job']['snapshot'] = apply_posting_details(job, criteria.locations)
            assessment, strengths, gaps = assessments.get(card['finder_id'], (None, None, None))
            card['job'].update(dossier(json.loads(assessment or '{}'), json.loads(strengths or '[]'),
                                       json.loads(gaps or '[]'), job.get('description'), card['job']['snapshot']))
        card['job']['web_fill_supported'] = web_fill_supported(job, form_to_review, card.get('answers'))
        if form_to_review is not None and job.get('ats') == 'workday' and not card.get('workday_on_approval'):
            card['job']['web_fill_supported'] = False
        if form_to_review and (card['job']['web_fill_supported'] or card['status'] == 'awaiting_answer'):
            form = prepared_review_form(card, job, candidate, memories, drafting=drafting)
            card['partial_fill_supported'] = form.ats in PARTIAL_FILL_ATS
            if card['status'] != 'awaiting_answer':
                profile = candidate()[0] if candidate() else {}
                refresh_review_letter(card, job, form, profile, template(bool(card.get('letter_mode'))), policy)
            form_to_review = card['form']
            answers = card['answers']
            questions = draft_questions(form, {**card, 'job': job}, candidate()) if eligible else []
            if drafting and eligible and (questions or answer_fact_inputs(form, {**card, 'job': job}, candidate())[2]):
                card['draft_pending'] = True
            elif questions:
                for field in questions:
                    if answers[field.id]['value']:
                        continue
                    answers[field.id] = Answer(source='draft unavailable', reason=(
                        'Answer drafting is off: the model is not configured. Enter your own answer.')).model_dump()
            complete_review(form, card, job, candidate(), applied)
            for field in form_to_review['fields']:
                if field['type'] == 'file':
                    formats = attachment_formats(form.ats, field['label'])
                    if formats and formats != ['pdf']:
                        field['upload_accept'] = ','.join('.' + ext for ext in formats)
            card['personal_choice_ids'] = [f.id for f in form.fields
                                           if personal_choice(f) and not explicit_choice(answers[f.id])]
            card['missing'] = missing(form, answers)
            if handoffs := eligibility_handoffs(form, answers):
                card['eligibility_handoffs'] = handoffs
                for key in handoffs:
                    answers[key].update(needs_review=True, reason=(
                        'Your profile does not establish which option applies. We left this blank for you to check.'))
            if form.ats != 'workday':
                card['status'] = 'needs_you' if card['missing'] else 'ready'
            if card['status'] == 'ready' and any(f.required and f.id in card['personal_choice_ids'] for f in form.fields):
                card['status'] = 'needs_you'
            letter_ids = [f['id'] for f in form_to_review['fields'] if writable_letter(FormField.model_validate(f))]
            card['review_question_ids'] = review_question_ids(form_to_review['fields'], answers, letter_ids)
            card['note_draft_ids'] = [f.id for f in form.fields if f.id in card['review_question_ids']
                                      and model_question(f, job, {}, from_notes=True)]
            card['review_snapshot'] = review_snapshot(card)
        fields = {f['id']: f['label'] or f['id'] for f in (card.get('form') or {}).get('fields', [])}
        card['missing_labels'] = [[fields.get(key, key) for key in group] for group in card.get('missing') or []]
        card['attachments'] = {key: Path(path).name for key,path in card.pop('files', {}).items()}
        card['can_prepare_workday'] = legacy_workday_draft(card)
        if card['status'] not in (*REVIEW, 'awaiting_answer'):
            for key in ('form','answers','letter','attachments'):
                card.pop(key, None)
        elif 'resume' in card['attachments']:
            card['resume_source_name'] = resume_name(card['attachments']['resume'], card.get('hashes', {}).get('resume'))
        for key in ('hashes','citations','original_drafts','proof_id','workday_draft_id','workday_saved','workday_questions','answer_fact_inputs'):
            card.pop(key, None)
        if fingerprint:
            updates.append((scope, job_id, fingerprint, json.dumps(card)))
    if updates:
        with store.db() as db:
            db.executemany("INSERT OR REPLACE INTO deck_reviews VALUES (?,?,?,?)", updates)


def cache_prepared_review(store, scope, job_id):
    card = store.get(scope, KIND, app_id(job_id))
    if not card:
        return {}
    with store.db() as db:
        row = db.execute("SELECT search_id,assessment,strengths,gaps,overall FROM finder_jobs WHERE scope=? AND id=?",
                         (scope, job_id)).fetchone()
    criteria = engine_criteria(saved_settings(store, scope, row['search_id'] if row else DEFAULT_SEARCH))
    if row and row['overall'] is None:
        refresh_fit(store, scope, row['search_id'], evidence(store, scope, criteria.profile))
        with store.db() as db:
            row = db.execute("SELECT search_id,assessment,strengths,gaps,overall FROM finder_jobs WHERE scope=? AND id=?",
                             (scope, job_id)).fetchone()
    if row and row['overall'] is not None:
        card['job'].update(score=round(row['overall']), overall=row['overall'], band=verdict_band(row['overall']))
    cards = [card]
    project_reviews(store, scope, cards, criteria, {job_id: tuple(row)[1:4]} if row else {},
                    {card['id']: store.get(scope, 'application', card['id'])})
    return cards[0]


def deck(store, scope, search_id=DEFAULT_SEARCH):
    criteria = engine_criteria(saved_settings(store, scope, search_id))
    profile = ranking_profile(criteria.profile, profile_summary(store, scope)['facts'])
    refresh_fit(store, scope, search_id, evidence(store, scope, profile))
    today = datetime.now(timezone.utc).date()
    labels = labels_for(store, scope)
    with store.db() as db:
        clearable = len(clearable_ids(db, scope, search_id))
        cards = search_cards(db, scope, search_id)
        history = signals(db, scope, today, search_id)
        run = latest_run(db, scope, search_id)
        pool = active_ids(db, scope, search_id)
        monday = week_start(chicago_today())
        used = weekly_ids(db, scope, monday, search_id)
        target = weekly_target(db, scope, search_id)
        visible = visible_job_ids(db, scope, search_id=search_id, include_history=True)
        rejected = rejected_ids(db, scope, search_id)
        rows = db.execute("""SELECT id,status,posting,assessment,strengths,gaps,overall,feedback,canonical_url,employer_key
            FROM finder_jobs WHERE scope=? AND search_id=? ORDER BY id DESC""", (scope, search_id)).fetchall()
        assessments = {}
        found_jobs, outside = [], set()
        applied = company_applications(db, scope)
        attempts = {row[0] for row in db.execute(
            "SELECT id FROM records WHERE scope=? AND kind='submission_attempt'", (scope,))}
        decisions = {}
        filtered = {c['finder_id'] for c in cards if c['status'] in PENDING_REVIEW
                    and board_employer(c['job']['company'], c['job'].get('description'))}
        by_id = {card['finder_id']: card['job'] for card in cards}
        recognized = saved_elsewhere(db, scope, search_id, (row for row in rows if row['id'] in by_id))
        listings = ListingHistory(today)
        for job_id, status, posting, assessment, strengths, gaps, overall, feedback, _, _ in rows:
            job = json.loads(posting)
            listings.add(job)
            if job_id in by_id and overall is not None:
                by_id[job_id].update(score=round(overall), overall=overall, band=verdict_band(overall))
            assessments[job_id] = (assessment, strengths, gaps)
            if job_id not in visible or job_id in rejected:
                filtered.add(job_id)
                continue
            decision, excluded = review_decision(job, criteria, today, profile)
            if job_id in by_id:
                if 'posted_at' in job or 'posted_at' in by_id[job_id]:
                    by_id[job_id]['posted_at'] = job.get('posted_at')
                decisions[job_id] = decision
                if status == 'new' and criteria.rule_profile and decision.cut:
                    filtered.add(job_id)
            if status == 'new' and excluded:
                outside.add(job_id)
            found_jobs.append(dict(id=job_id, status=status, title=job.get('title'), company=job.get('company'),
                                   excluded=feedback == 'no' or job_id in outside or labels.get(job_id, {}).get('label') == 'no'))
        skipped = {row[0] for row in db.execute("SELECT id FROM finder_jobs WHERE scope=? AND search_id=? AND status='skipped'",
                                               (scope, search_id))}
    for job in by_id.values():
        for key in ('rank_adjustment', 'rank_score', 'rank_reason'):
            job.pop(key, None)
    scores = {job_id: review_score(job, job_id, history, today) for job_id, job in by_id.items()}

    for job_id, decision in decisions.items():
        scores[job_id].update(rule_rank=decision.rank,
                              rule_reasons=[r.model_dump() for r in decision.reasons])

    def priority(card):
        job_id = card['finder_id']
        job = {**card['job'], **scores[job_id]}
        return review_sort_key(job, job_id, today, outside=job_id in outside)

    cards.sort(key=priority)
    skipped.update(rejected)
    skipped.update(job_id for job_id, label in labels.items() if label.get('label') == 'no')
    skipped_cards = [dict(card, status='skipped') for card in cards
                     if card['status'] in PENDING_REVIEW and card['finder_id'] in skipped]
    cards = [card for card in cards
             if card['status'] not in PENDING_REVIEW
             or (card['finder_id'] not in skipped and card['finder_id'] not in filtered)]
    applications = {app['id']: app for app in store.all(scope, 'application')}
    project_reviews(store, scope, cards, criteria, assessments, applications)
    for card in cards:
        job_id = card['finder_id']
        tags = company_tags(applied, card['job']['company'], job_id)
        card['job'].update(scores[job_id], company_history_tags=tags, duplicate_company=bool(tags))
        if job_id in recognized:
            card['job']['saved_in_other_searches'] = recognized[job_id]
    pipeline = []
    for card in [*cards, *skipped_cards]:
        record = applications.get(card['id'], {})
        item = {key: card.get(key) for key in ('id', 'finder_id', 'status', 'reason',
                                               'missing_labels', 'screenshot', 'accepted_at', 'readback',
                                               'can_prepare_workday', 'captcha', 'retry_at')}
        if card.get('handoff') and card['status'] in ('captcha_pending', 'awaiting_verification'):
            item['handoff'] = card['handoff']
        if card['id'] not in attempts and retryable_card(card, record):
            item['can_retry_preparation'] = True
            if card['status'] == 'unsupported':
                item['reason'] = 'Retry preparation to check this posting for application questions.'
        if search_id != DEFAULT_SEARCH:
            item['search_id'] = search_id
        item['job'] = {key: card['job'].get(key) for key in ('company', 'title', 'url', 'employer_url', 'ats', 'web_fill_supported')}
        if record.get('submitted_at'):
            item['status'] = 'submitted'
        elif card['status'] == 'needs_manual' and card.get('draft_pending'):
            item['draft_pending'] = True
        pipeline.append(item)
    cards = [card for card in cards if card['status'] != 'rejected_by_user']
    ranked_picks = (card['finder_id'] for card in cards if card['finder_id'] in used)
    weekly_review_ids = review_ids(ranked_picks, pipeline)
    weekly = set(weekly_review_ids)
    waiting = {item['finder_id'] for item in pipeline if item['status'] == 'awaiting_answer'} & used
    focus = 0
    for card in cards:
        job = card['job']
        if card['status'] in ('ready', 'needs_you', 'awaiting_answer'):
            job.update(listings.context(job))
            reviewable = card['finder_id'] in waiting or (card['finder_id'] in weekly and job.get('web_fill_supported'))
            if focus < 5 and reviewable and (job.get('overall') or 0) >= 30:
                focus += 1
                job['weekly_focus'] = focus
    card_ids = {card['id'] for card in pipeline}
    for record in applications.values():
        if search_id != DEFAULT_SEARCH or record['id'] in card_ids or record['id'].startswith('finder-'):
            continue
        job = record.get('job') or {}
        status = 'submitted' if record.get('submitted_at') or record['status'] == 'applied' else record['status']
        posting = dict(
            company=job.get('company'), title=job.get('title'), ats=record.get('ats') or job.get('ats'),
            employer_url=job.get('employer_url'), url=record.get('url') or job.get('url'))
        posting['web_fill_supported'] = web_fill_supported(posting)
        pipeline.append(dict(id=record['id'], status=status, job=posting))
    prepared_ids = used | {card['finder_id'] for card in cards + skipped_cards}
    unprepared = sum(job['status'] in ('new', 'saved') and not job['excluded'] and job['id'] not in prepared_ids
                     for job in found_jobs)
    counts = Counter(c['status'] for c in cards)
    return dict(cards=cards, pipeline=pipeline, found_jobs=found_jobs, clearable_count=clearable,
                finder_run=dict(run) if run else None,
                weekly_review_ids=weekly_review_ids,
                weekly=dict(monday=monday, found=len(pool) if pool is not None else unprepared + len(used),
                            picked=len(used), **target),
                counts=counts, unprepared=unprepared, submit_enabled=submit_enabled(),
                workday_draft_only=workday_draft_only_enabled(),
                placeholder_files=dry_run_placeholder_files(), cost_usd=sum(c.get('cost_usd',0) for c in cards))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('prepare','accept','save','status','questions'))
    parser.add_argument('id', nargs='?', type=int)
    parser.add_argument('--edits', default='{}', help='JSON object keyed by form field ID')
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--refresh', action='store_true', help='Replace a previous dry-run card with a fresh preparation.')
    parser.add_argument('--accept-anyway', action='store_true')
    parser.add_argument('--remember', action=argparse.BooleanOptionalAction, default=False,
                        help='Remember explicit answers on save. Approval always remembers eligible answers.')
    args = parser.parse_args()
    if args.refresh and args.action != 'prepare':
        parser.error('--refresh is only valid with prepare.')
    root = Path(os.getenv('CAREER_DATA_DIR', Path(__file__).resolve().parents[3] / '.data'))
    scope = 'local-candidate'
    store = Store(root / 'deck-offline' if args.offline else root)
    if args.action == 'questions':
        print(json.dumps(sorted(store.all(scope, 'question_bank'), key=lambda q: (-q['count'], q['id'])), indent=2))
        return
    Backlog(store, scope)
    if args.offline:
        from .deck_offline import seed
        seed(store, scope)
        if args.id == 2:
            from .workday_offline import seed_workday
            seed_workday(store, scope)
    if args.action == 'status':
        snapshot = deck(store, scope)
        summary = {k:v for k,v in snapshot.items() if k != 'cards'}
        summary['cards'] = []
        for c in snapshot['cards']:
            if args.id is not None and c['finder_id'] != args.id:
                continue
            item = {k:c.get(k) for k in ('finder_id','status','cost_usd','held_usd','reason','screenshot','missing')}
            if args.id is not None and c.get('form'):
                item['flags'] = c.get('flags', [])
                item['questions'] = []
                for field in c['form']['fields']:
                    if field['type'] == 'hidden':
                        continue
                    answer = c['answers'][field['id']]
                    question = {k:field[k] for k in ('id','label','type','required','options')}
                    question.update(needs_review=answer['needs_review'],
                                    source=answer['source'] or ('needs you' if answer['needs_review'] else 'skipped'))
                    item['questions'].append(question)
            summary['cards'].append(item)
        print(json.dumps(summary, indent=2))
        return
    if args.id is None:
        parser.error('A Finder job ID is required.')
    with (store.app_path.parent / 'worker.lock').open('a', encoding='utf-8') as lock:
        lock_exclusive(lock)
        if args.action == 'prepare':
            card = enqueue_prep(store, scope, args.id, offline=args.offline, refresh=args.refresh)
            rid = card['prep_run_id']
        else:
            card = store.get(scope, KIND, app_id(args.id))
            if not card:
                parser.error('Prepare the Finder job first.')
            edits = json.loads(args.edits)
            if not isinstance(edits, dict):
                parser.error('--edits requires a JSON object keyed by question ID.')
            if args.action == 'save' and (not edits or card['status'] == 'awaiting_answer'):
                parser.error('Save requires explicit edits to a prepared card.')
            card = decide(store, scope, args.id, action=args.action, version=card['version'], edits=edits,
                          anyway=args.accept_anyway, live=args.action == 'accept' and submit_enabled() and not args.offline,
                          remember=args.remember)
            if args.action == 'save':
                print(json.dumps(dict(finder_id=args.id, status=card['status'])))
                return
            rid = card['apply_run_id']
            if card.get('workday_on_approval') and not args.offline:
                print(json.dumps(dict(finder_id=args.id, status=card['status'], run_id=rid)))
                return  # The worker owns the tab while the candidate reviews the rest of the stack.
        with store.db() as db:
            claimed = db.execute("UPDATE runs SET status='running' WHERE scope=? AND id=? AND status='queued' RETURNING payload",
                                 (scope, rid)).fetchone()
        if claimed:
            card = execute_deck(store, dict(id=rid, scope=scope, payload=json.loads(claimed[0])))
        print(json.dumps({k:card.get(k) for k in ('finder_id','status','cost_usd','reason','screenshot')}, indent=2))


if __name__ == '__main__':
    main()

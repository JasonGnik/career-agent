#!/usr/bin/env python3
"""Create a synthetic workspace for the browser verification skill."""
import argparse
import json
import os
from pathlib import Path
from runpy import run_path
from shutil import copytree

from career_agent.application_approvals import current_draft, save_review
from career_agent.application_judgment import answers_for_job
from career_agent.applications import prepare_application
from career_agent.apply_deck import enqueue_prep, execute_deck
from career_agent.ats_schema import FormField, Option, parse_posting
from career_agent.career_interview import next_questions
from career_agent.deck_offline import fixture_with_letter, seed
from career_agent.deck_writing import letter_pdf
from career_agent.finder.backlog import Backlog
from career_agent.finder.labels import load_batch
from career_agent.finder.options import Selections
from career_agent.finder.queue import stored_settings
from career_agent.packet_materials import packet_attachments
from career_agent.profile_facts import import_document, profile_facts, record_answer
from career_agent.review_packets import BuildPacketRequest, build_packet
from career_agent.store import Store, now
from career_agent.workday_offline import seed_workday

SCOPE = 'local-candidate'
FIXTURES = Path(__file__).resolve().parents[3] / 'backend/tests/fixtures'
RESUME = b"""Taylor Placeholder
QA Engineer
Austin, Texas, United States
taylor@example.test
Experience
QA Engineer at Sample Tool Company
August 2021 - Present
Austin, Texas
- Used Python and SQL to test 12 synthetic devices and cut repeat manual checks by 25%.
- Onboarded 25 support teams and taught them to build customer-service automation workflows.
Skills
Python, SQL
"""
PACKET_ROOT = 'https://job-boards.greenhouse.io/example/jobs/'
YES_NO = [Option(value='yes', label='Yes'), Option(value='no', label='No')]


def question(key, label, kind, options=(), description=''):
    return FormField(id=key, name=key, label=label, type=kind, raw_type=kind,
                     options=list(options), description=description, required=True)


def intercom_form(posting):
    form = fixture_with_letter(posting)
    form.locations = ['United States']
    form.fields.extend([
        question('motivation', 'Why are you interested in working at Intercom?', 'textarea'),
        question('ordinary', 'Before seeing this job posting, how familiar were you with Intercom?',
                 'single_select', [Option(value='never', label='Never heard of it before'),
                                   Option(value='familiar', label='Very familiar')]),
        question('consent', 'Do you consent to a background check?', 'boolean'),
        question('work', 'Are you authorized to work without restriction in the United States?', 'boolean'),
        question('export', 'US Export Control laws 2026: Are you a citizen, national or permanent resident '
                 'of Iran, Cuba, North Korea or Syria?', 'single_select', YES_NO),
        question('followup', 'US Export Control laws 2026: Do you hold an ADDITIONAL citizenship, nationality, '
                 'or permanent residency of any other country that is NOT Iran, Cuba, Syria or North Korea?',
                 'single_select', [*YES_NO, Option(value='na', label='N/A')],
                 'If you answered No to above question(s), choose N/A here.'),
    ])
    return form


def finder_job(store, job_id, company, title, url, *, status='saved', **details):
    job = dict(company=company, title=title, url=url, employer_url=url, location='Chicago, IL', **details)
    with store.db() as db:
        db.execute("""INSERT INTO finder_jobs(id,scope,run_id,canonical_url,company_key,route,posting,created_at,status)
                      VALUES (?,?,'verification',?,?,'fixture',?,?,?)""",
                   (job_id, SCOPE, url, company.lower(), json.dumps(job), now(), status))


def prepare_card(store, job_id, *, offline, reader=None):
    enqueue_prep(store, SCOPE, job_id, offline=offline)
    run = store.claim()
    if reader:
        return execute_deck(store, run, reader=reader)
    return execute_deck(store, run)


def seed_packets(store):
    cover_call = run_path(str(FIXTURES.parent / 'cover_fake.py'))['cover_call']
    for job_id, title, prepared in [('packet-ready', 'Fixture QA Engineer', True),
                                    ('packet-preview', 'Fixture Tool Tester', False)]:
        url = PACKET_ROOT + ('203' if prepared else '204')
        store.put(SCOPE, 'job', job_id, dict(title=title, company='Paper Lantern', url=url, fit_tier='fit',
                                            description='Build test tools in Python and SQL.',
                                            requirements=['Python', 'SQL']))
        form = fixture_with_letter(parse_posting(url))
        packet = build_packet(store, SCOPE, job_id, BuildPacketRequest(form=form), cover_call=cover_call)
        if prepared:
            version = packet['draft_version']
            app = prepare_application(store, SCOPE, job_id, packet_version=version)
            document = store.get(SCOPE, 'document', packet['source_resume_id'])
            files = packet_attachments(store, SCOPE, packet, document)
            run_id = store.enqueue(SCOPE, {})
            store.finish(SCOPE, run_id, 'completed', dict(
                snapshot={'application_id': app['id']}, report={'status': 'ready_for_review'}))
            save_review(store, SCOPE, app, page_url=url, fields={}, answers={},
                        source_answers=answers_for_job(store, SCOPE, job_id), judgments={},
                        cover=files.get('cover_letter'), steps=[], run_id=run_id, browser_pid=0,
                        ats_packet={'packet_version': version, 'resume_sha256': files['resume']['sha256']})
            if not current_draft(store, SCOPE, job_id, app['id']):
                raise RuntimeError('The prepared verification packet has no matching review draft.')


def seed_workspace(work):
    root = work / 'seed/deck-offline'
    store = Store(root)
    Backlog(store, SCOPE)
    seed(store, SCOPE)
    seed_workday(store, SCOPE)
    (root / 'apply-profile.json').write_text(json.dumps(dict(
        first_name='Taylor', last_name='Placeholder', email='taylor@example.test',
        work_authorized_us=True, needs_sponsorship=False,
        standard_answers=[dict(match=['^are you a us citizen$'], answer='Yes')])))

    import_document(store, SCOPE, RESUME, 'verification-resume.txt', 'resume')
    pending = {'criteria.target_roles', 'criteria.locations'}
    for prompt in next_questions(profile_facts(store, SCOPE)):
        if prompt['id'] not in pending:
            record_answer(store, SCOPE, prompt['id'], 'Decline to answer')
    (work / 'verification-resume.txt').write_bytes(RESUME)
    (work / 'verification-resume.pdf').write_bytes(letter_pdf(RESUME.decode()))
    store.put(SCOPE, 'settings', 'finder_criteria', stored_settings(
        Selections(role_list=['QA Engineer'], cities=['Chicago, IL'], target_count=5, auto_apply_only=False)))

    captures = json.loads((FIXTURES / 'finder/label_snapshots.json').read_text())
    intercom = next(row for row in captures if row['name'] == 'intercom_chicago_pay')
    finder_job(store, 3, 'Intercom', intercom['title'], PACKET_ROOT + '103',
               description=intercom['description'], salary=intercom['salary'])
    finder_job(store, 4, 'Manual Studio', 'Fixture iCIMS Engineer', 'https://example.icims.com/jobs/104')
    for job_id in (5, 6):
        finder_job(store, job_id, f'Label Studio {job_id}', f'Fixture label {job_id}', f'https://employer.example/jobs/{job_id}',
                   status='skipped')
    for job_id, offline, reader in [(1, True, None), (2, True, None), (3, False, intercom_form), (4, False, None)]:
        card = prepare_card(store, job_id, offline=offline, reader=reader)
        if card['status'] not in {'ready', 'needs_you', 'unsupported'}:
            raise RuntimeError(f"Fixture {job_id} ended in {card['status']}: {card.get('reason')}")
    csv = work / 'label-set.csv'
    csv.write_text('id\n5\n6\n')
    load_batch(store, SCOPE, csv)

    seed_packets(store)
    for status in ('submitted', 'interview', 'offer', 'rejected'):
        store.put(SCOPE, 'application', f'history-{status}', dict(
            job_id=f'history-{status}',
            job=dict(company=f'Fixture {status.title()}', title='Historical QA Engineer'),
            status=status, **({'submitted_at': now()} if status == 'submitted' else {})))
    copytree(root, work / 'data')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path, help='An empty directory created by mktemp')
    work = parser.parse_args().work.resolve()
    if (not work.name.startswith('verify-career-agent.') or not work.is_dir() or any(work.iterdir())
            or 'CAREER_ALLOW_SUBMIT' in os.environ):
        parser.error('Use an empty verify-career-agent.* directory and unset CAREER_ALLOW_SUBMIT.')
    os.environ.update(CAREER_CONFIG_ENV_ONLY='1', CAREER_DATA_DIR=str(work / 'seed/deck-offline'))
    os.environ.setdefault('CAREER_ALLOW_LIVE', '0')
    seed_workspace(work)


if __name__ == '__main__':
    main()

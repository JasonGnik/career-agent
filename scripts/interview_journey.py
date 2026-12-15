"""Run private synthetic conversations through Finder and local ATS replicas."""
import argparse
import json
import os
import sys
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import httpx

from career_agent.api import LOCAL_SCOPE as SCOPE
from career_agent.apply_deck import attachment, decide, enqueue_prep, execute_deck
from career_agent.deck_browser import fill_approved
from career_agent.deck_writing import letter_pdf
from career_agent.finder.backlog import Backlog
from career_agent.finder.criteria import JobRecord
from career_agent.finder.queue import engine_criteria, saved_settings
from career_agent.interview_intake import Turn, interview
from career_agent.store import Store

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend/tests'))
from test_ats_filler import ROOT, replica


def local_fill(form, draft, files, hashes, company, screenshot, *, authorized, verify_schema):
    if authorized or verify_schema() != form:
        raise ValueError('The dry run needs a reviewed, unchanged fixture.')
    html = (ROOT / 'replicas' / (form.ats + '.html')).read_bytes()
    writes = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write(html)

        def do_POST(self):
            writes.append(self.path)
            self.send_error(405)

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            url = f'http://127.0.0.1:{server.server_port}/apply'
            result = fill_approved(form.model_copy(update={'apply_url': url}), draft, files, hashes, company, screenshot)
        finally:
            server.shutdown()
            worker.join(timeout=5)
    assert not writes and not result['submit_clicked']
    print('Readback', [item['status'] for item in result['readback']])
    return result


def journey(store, case, output):
    state = interview(store, SCOPE)
    for i, reply in enumerate(case['messages'] + case['followups'], 1):
        pending = [*state['issues'], *state['missing']]
        turn = Turn(text=reply, focus=next(iter(pending), None)) if isinstance(reply, str) else Turn(**reply)
        state = interview(store, SCOPE, turn)
        if i == len(case['messages']) or i == len(case['messages']) + len(case['followups']):
            print(i, 'turns, pending', *state['issues'], *state['missing'])
    confirmed = interview(store, SCOPE, Turn(confirm=True))
    assert confirmed['confirmed']
    criteria = engine_criteria(saved_settings(store, SCOPE))
    criteria.validate_for_run()
    backlog = Backlog(store, SCOPE)
    board = case['board']
    _, form, _ = replica(board)
    for index, job in enumerate(case['jobs']):
        url = form.apply_url if index == 0 else f'https://example.invalid/jobs/{index}'
        record = JobRecord(url=url, posted_at=None, route='fixture', board=board, **job)
        backlog.save('journey', record, url, job['company'].lower(), employer=dict(ats=form.ats, employer_url=url))
    matches, _ = backlog.rank(criteria, date.today())
    print('Finder kept', [row['id'] for row in matches])
    selected = matches[0]
    assert len(matches) == 1 and selected['url'] == form.apply_url
    job_id = selected['id']
    backlog.mark(job_id, 'yes', '', 'saved')
    enqueue_prep(store, SCOPE, job_id)
    transport = httpx.MockTransport(lambda req: httpx.Response(404))
    card = execute_deck(store, store.claim(), reader=lambda posting: form, transport=transport)
    print('Flashcard', card['status'], card.get('reason'), card.get('missing'))
    edits = dict(case['review'])
    for field in form.fields:
        if field.file_upload and field.required:
            edits[field.id] = attachment(store, job_id, field.id, letter_pdf(case['resume']))
    decide(store, SCOPE, job_id, action='accept', version=card['version'], edits=edits,
           confirmed_fields=list(edits), live=False)

    result = execute_deck(store, store.claim(), reader=lambda posting: form, filler=local_fill, transport=transport)
    shot = store.app_path.parent / 'apply-screenshots' / f'finder-{job_id}.png'
    if shot.exists():
        output.write_bytes(shot.read_bytes())
    print('Dry run', result['status'], result.get('reason'))
    assert result['status'] == 'dry_run_filled'
    with store.db() as db:
        assert not db.execute("SELECT 1 FROM records WHERE kind='submission_attempt'").fetchone()


if __name__ == '__main__':
    if 'CAREER_ALLOW_SUBMIT' in os.environ:
        raise SystemExit('Unset submission settings before replay.')
    os.environ.update(CAREER_CONFIG_ENV_ONLY='1', CAREER_ALLOW_LIVE='0', CAREER_BROWSER_PROFILE='0')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cases', type=Path, nargs='+')
    for path in parser.parse_args().cases:
        print(path.stem)
        with TemporaryDirectory() as root:
            journey(Store(Path(root)), json.loads(path.read_text()), path.with_suffix('.png'))

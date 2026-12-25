"""One process, one posting. Never enable submission or use a saved browser profile."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import sys
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from career_agent import apply_deck as deck, deck_browser, deck_workday
from guard import install, SchemaTransport

folder = Path.cwd()
row = json.loads(sys.argv[1])
ats = row['ats']
data = Path(os.environ['CAREER_DATA_DIR'])
dom = Path(__file__).with_name('dom.js').read_text()


def save(name, value):
    path = folder / (name + '.json')
    path.with_suffix('.tmp').write_text(json.dumps(value, ensure_ascii=False, default=str))
    path.with_suffix('.tmp').replace(path)


def log(entry):
    with open('events.jsonl', 'a') as stream:
        print(json.dumps(entry), file=stream)


def event(note, **kwargs):
    log({'event': note})
    if note in ('needs_captcha', 'needs_email_verification'):
        raise ValueError(note)


def capture(page):
    try:
        save('dom', page.evaluate(dom))
        page.screenshot(path='validated.png', full_page=True, timeout=6000,
                        mask=[page.locator('input[type=password],input[autocomplete=one-time-code]')])
    except Exception as exc:
        log({'capture_error': type(exc).__name__})


def secure(browser):
    context = browser.new_context(service_workers='block', accept_downloads=False)
    install(context, ats, log)

    def response(r):
        if r.request.resource_type == 'document' or r.request.method != 'GET':
            log({'host': urlsplit(r.url).hostname, 'method': r.request.method, 'http': r.status})

    context.on('response', response)
    return context


def visit(form=None):
    with sync_playwright() as pw, pw.chromium.launch(headless=True) as browser:
        context = secure(browser)
        page = context.new_page()
        try:
            if form and ats == 'workday':
                guard = deck_workday.WorkdayGuard(context, page, form, allow_finalize=False)
                profile = json.loads((folder.parent.parent / 'profile.json').read_text())
                account = deck_workday.WorkdayAccount(folder, urlsplit(form.apply_url).hostname, profile['email'])
                page.goto(form.apply_url, wait_until='domcontentloaded', timeout=30000)
                deck_workday.open_wizard(page, guard, account, event, draft_only=True)
                return 'Workday wizard requires further steps'
            page.goto(row['url'], wait_until='domcontentloaded', timeout=30000)
            page.wait_for_timeout(1800)
            return 'unsupported' if not deck.parse_deck_posting(row['url']) else 'no saved form'
        finally:
            capture(page)


def prepare_new(posting):
    """A new adapter can be exercised before its postings exist in the saved deck."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        shutil.copyfile(data / 'application.db', root / 'application.db')
        shutil.copytree(data / 'uploads', root / 'uploads')
        store = deck.Store(root)
        with store.db() as db:
            [(scope,)] = db.execute("SELECT DISTINCT scope FROM records WHERE kind='apply_card'").fetchall()
        form = deck.normalize_deck_form(deck.read_deck_form(posting, transport=SchemaTransport()))
        profile, paths, config = deck.load_profile(store, scope, ats=form.ats)
        job = dict(company=form.board, title=form.title, location=', '.join(form.locations),
                   ats=form.ats, description='', employer_url=row['url'])
        answers, _ = deck.draft_answers(store, scope, form, job, profile,
                                         {k: Path(v).name for k, v in paths.items()}, config,
                                         deck.profile_summary(store, scope)['facts'])
        return dict(job=job, form=form.model_dump(), answers={k: a.model_dump() for k, a in answers.items()},
                    files=paths, hashes={k: hashlib.sha256(Path(v).read_bytes()).hexdigest()
                                         for k, v in paths.items()}, status='unreviewed')


def run():
    if 'CAREER_ALLOW_SUBMIT' in os.environ or deck.submit_enabled():
        raise RuntimeError('Unsafe configuration')
    db = sqlite3.connect(f'file:{data}/application.db?mode=ro', uri=True)
    record = db.execute("""SELECT payload FROM records WHERE kind='apply_card'
                         AND json_extract(payload,'$.job.employer_url')=?""", (row['url'],)).fetchone()
    posting = deck.parse_deck_posting(row['url'])
    if record:
        card = json.loads(record[0])
    elif posting and posting.ats == ats and ats != 'workday':
        try:
            card = prepare_new(posting)
        except Exception:
            visit()
            raise
    else:
        return {'reason': visit()}
    form = deck.ApplicationForm.model_validate(card['form'])
    if not posting or form.apply_url != posting.apply_url or form.ats != ats:
        return {'reason': visit()}
    answers = card['answers']
    hashes = card['hashes']
    save('review', dict(form=card['form'], answers=answers, hashes=hashes,
                        accepted_at=card.get('accepted_at'), status=card['status'], flags=card.get('flags')))
    if ats == 'workday':
        return {'reason': visit(form)}
    try:
        bound = deck.reconcile_form(form, deck.read_deck_form(posting, transport=SchemaTransport()), answers)
    except Exception as exc:
        log({'schema_error': type(exc).__name__})
        visit()
        return {'reason': 'schema lookup failed', 'error': type(exc).__name__}
    if not bound or bound[2]:
        visit()
        return {'reason': 'schema changed'}
    form, answers, _ = bound
    draft = deck.Draft(answers=answers, **deck.coverage(form.fields, {k for k,a in answers.items() if a['value']}))
    files = {k: data / 'uploads' / Path(v).name for k,v in card['files'].items()}
    if any(f.file_upload and answers[f.id]['value'] == 'cover_letter' for f in form.fields):
        path = files['cover_letter'] = folder / 'cover-letter.pdf'
        if card.get('letter'):
            content = deck.letter_pdf(card['letter'])
        else:
            from career_agent.letter_policy import LetterPolicy
            if 'cover_letter' not in hashes:
                visit()
                return {'reason': 'missing approved letter'}
            content = LetterPolicy(mode='blank').pdf(None)
        path.write_bytes(content)
        hashes.setdefault('cover_letter', hashlib.sha256(content).hexdigest())
    for key, path in files.items():
        if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != hashes[key]:
            visit()
            return {'reason': 'missing or changed attachment', 'role': key}
    save('inputs', dict(form=form.model_dump(), answers=answers, hashes=hashes))
    prepare = deck_browser.prepare_route

    def prepare_route(route, url, **options):
        if ats == 'ashby':
            options['ashby_live'] = True
        return prepare(route, url, **options)

    def open_browser(pw, *, live):
        if live:
            raise RuntimeError('Unexpected submit mode')
        browser = pw.chromium.launch(headless=True)
        context = secure(browser)
        close = browser.close
        if ats == 'ashby':
            add = context.add_init_script

            def init(script):
                # Let the real widget handle files. Independent routing still denies answer autosaves.
                if "input[type=file]" in script and "stopImmediatePropagation" in script:
                    log({'event': 'real_file_events'})
                    return
                add(script)

            context.add_init_script = init

        def finish():
            try:
                capture(context.pages[0])
            finally:
                close()
        browser.close = finish
        return browser, context

    def originals(form, draft, folder, placeholders):
        return draft, files, hashes

    with patch.object(deck_browser, 'prepare_route', prepare_route), \
         patch.object(deck_browser, 'open_browser', open_browser), \
         patch.object(deck_browser, 'dry_run_attachments', originals):
        result = deck_browser.fill_approved(form, draft, files, hashes, card['job']['company'],
                                            folder / 'product.png', authorized=False, event=event)
    result.pop('final_url', None)
    result['attachment_mode'] = 'original input bytes'
    result['local_file_only'] = ats == 'lever'
    return result


if __name__ == '__main__':
    try:
        save('outcome', run())
    except ValueError as exc:
        save('outcome', {'reason': str(exc)[:300]})
    except Exception as exc:
        save('outcome', {'error': type(exc).__name__, 'reason': 'exception'})
        raise

"""One process, one freshly prepared posting, one decision. Never authorize submission."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import Browser, sync_playwright

from budget import configure
from guard import install, SchemaTransport

folder = Path.cwd()
row = json.loads(sys.argv[1])
ats = row['ats']
data = Path(os.environ['CAREER_DATA_DIR'])
dom = Path(__file__).with_name('dom.js').read_text()
configure(data, Path(os.environ['READINESS_BUDGET']))

from career_agent import apply_deck as deck, deck_browser, deck_workday
from career_agent.workday_accounts import WorkdayAccount
from pipeline import prepare


def save(name, value):
    path = folder / (name + '.json')
    path.with_suffix('.tmp').write_text(json.dumps(value, ensure_ascii=False, default=str))
    path.with_suffix('.tmp').replace(path)


def log(entry):
    with open('events.jsonl', 'a') as stream:
        print(json.dumps(entry), file=stream)


def event(note, **kwargs):
    if note == 'verification_poll':
        keys = ('attempt', 'elapsed_s', 'outcome', 'seen', 'future', 'stale', 'rejected', 'errors')
        log({'event': note, **{k:kwargs[k] for k in keys if k in kwargs}})
    else:
        log({'event': note})
    if note in ('needs_captcha', 'needs_email_verification'):
        raise ValueError(note)


def capture(page):
    try:
        save('dom', page.evaluate(dom))
        page.screenshot(path='validated.png', full_page=True, timeout=6000,
                        mask=[page.locator('input[type=password],input[autocomplete=one-time-code],input[maxlength="1"],[id^="pin-code-"],input[id*="otp" i],input[name*="verification" i]')])
    except Exception as exc:
        log({'capture_error': type(exc).__name__})


def instrument(context, origin=None, *, candidate=False):
    if origin:
        install(context, ats, log, origin=origin, candidate=candidate)
    else:
        install(context, ats, log)

    def response(r):
        if r.request.resource_type == 'document' or r.request.method != 'GET':
            log({'host': urlsplit(r.url).hostname, 'method': r.request.method, 'http': r.status,
                 'document': r.request.resource_type == 'document', 'cf': bool(r.headers.get('cf-ray')),
                 'mitigated': r.headers.get('cf-mitigated')})

    context.on('response', response)
    if candidate and ats == 'oracle':
        from gate_oracle import describe

        def describe_write(request):
            if metadata := describe(request):
                log(metadata)
        context.on('request', describe_write)
    if candidate:
        context.on('requestfailed', lambda r: log({'failed_host': urlsplit(r.url).hostname, 'type': r.resource_type})
                   if r.resource_type in ('script', 'document', 'xhr', 'fetch') else None)


def visit(url=None):
    with sync_playwright() as pw, pw.chromium.launch(headless=False, channel='chromium') as browser:
        context = browser.new_context(service_workers='block', accept_downloads=False)
        instrument(context)
        page = context.new_page()
        try:
            page.goto(url or row['url'], wait_until='domcontentloaded', timeout=30000)
            page.wait_for_timeout(1800)
        except Exception as exc:
            log({'visit_error': type(exc).__name__})
        finally:
            capture(page)


def reuse_account(root, host, email):
    directory = os.environ.get('READINESS_ACCOUNTS')
    if not directory:
        return WorkdayAccount(root, host, email)
    vault = Path(directory).resolve()
    account = WorkdayAccount(vault, host, email)
    ledger = vault / 'ledger.jsonl'
    if ledger.exists():
        with (vault / 'lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            entries = map(json.loads, ledger.read_text().splitlines())
            record = next((d for d in entries if d['site'] == host), None)
            if record:
                source = Path(record['password_file']).resolve()
                if not source.is_relative_to(vault) or record['email'] != email:
                    raise ValueError('Account outside vault or email mismatch')
                account.path = source
    if account.status() == 'signed_in':
        log({'event': 'existing_account'})
    return account


def wizard(card, form):
    store = deck.Store(data)
    with store.db() as db:
        [(scope,)] = db.execute("SELECT DISTINCT scope FROM records WHERE kind='apply_card'").fetchall()
    create = Browser.new_context
    fill_step = deck_workday.fill_step
    steps = []

    def context(browser, **options):
        options.update(service_workers='block', accept_downloads=False)
        ctx = create(browser, **options)
        instrument(ctx, form.apply_url)
        close = browser.close

        def finish():
            try:
                if ctx.pages:
                    capture(ctx.pages[0])
            finally:
                close()
        browser.close = finish
        return ctx

    def step(page, form, title, *args, **kw):
        result = fill_step(page, form, title, *args, **kw)
        rows, gaps, fields, answers = result
        steps.append(title)
        save(f'step-{len(steps)}', dict(title=title, rows=rows, fields=[f.model_dump() for f in fields],
                                       answers=answers, gaps=[f.id for f in gaps], dom=page.evaluate(dom)))
        return result

    def gap(*args):
        raise ValueError('Workday requires an answer on this step.')

    host = urlsplit(form.apply_url).hostname
    tenant_lock = Path(os.environ['READINESS_BUDGET']) / (host + '.lock')
    with tenant_lock.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with (patch.object(Browser, 'new_context', context), patch.object(deck_workday, 'fill_step', step),
              patch.object(deck_workday, 'WorkdayAccount', reuse_account)):
            result = deck_workday.fill_workday(store, scope, card, form, folder / 'product.png', event, gap)
    result.pop('workday_draft_id', None)
    return result


def guarded_reader(pw, *, live):
    if live:
        raise RuntimeError('Unexpected live reader')
    browser = pw.chromium.launch(channel='chromium', headless=False)
    context = browser.new_context(service_workers='block', accept_downloads=False)
    instrument(context)
    close = browser.close

    def finish():
        try:
            if context.pages:
                capture(context.pages[0])
                for name in ('dom.json', 'validated.png'):
                    if Path(name).exists():
                        Path(name).replace('reader-' + name)
        finally:
            close()
    browser.close = finish
    return browser, context


def run():
    if 'CAREER_ALLOW_SUBMIT' in os.environ or deck.submit_enabled() or os.getenv('DISPLAY') in ('', ':4', None):
        raise RuntimeError('Unsafe configuration')
    try:
        card = prepare(data, row, save, log)
    finally:
        os.environ.pop('ANTHROPIC_API_KEY', None)
    save('review', {k: card.get(k) for k in ('form', 'answers', 'hashes', 'status', 'flags', 'missing', 'letter')})
    if card['status'] != 'filling':
        posting = deck.parse_deck_posting(row['url'])
        visit(posting.apply_url if posting else None)
        return dict(status=card['status'], reason=card.get('reason') or card['status'], submit_clicked=False)
    form = deck.ApplicationForm.model_validate(card['form'])
    posting = deck.parse_deck_posting(row['url'])
    if not posting or form.apply_url != posting.apply_url or form.ats != ats or card.get('authorized_submit'):
        raise ValueError('Posting or authorization changed')
    answers, hashes = card['answers'], card['hashes']
    save('inputs', dict(form=form.model_dump(), answers=answers, hashes=hashes))
    if ats == 'workday':
        return wizard(card, form)
    if os.getenv('READINESS_MAIL'):
        from candidate import candidate_wizard
        return candidate_wizard(data, card, form, event, instrument, capture, save, dom)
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
    files = {k: Path(v) for k,v in card['files'].items()}
    for key, path in files.items():
        if not path.resolve().is_relative_to(data) or path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != hashes[key]:
            visit()
            return {'reason': 'missing or changed attachment', 'role': key}
    save('inputs', dict(form=form.model_dump(), answers=answers, hashes=hashes))
    original_route = deck_browser.prepare_route

    def prepare_route(route, url, **options):
        if ats == 'ashby':
            options['ashby_live'] = True
        return original_route(route, url, **options)

    def open_browser(pw, *, live):
        if live:
            raise RuntimeError('Unexpected submit mode')
        browser = pw.chromium.launch(channel='chromium', headless=False)
        context = browser.new_context(service_workers='block', accept_downloads=False)
        instrument(context)
        if hasattr(deck_browser, 'minimize'):
            context.on('page', deck_browser.minimize)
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
         patch.object(deck_browser, 'browser_mode', return_value={'headed': True, 'persistent_profile': False}), \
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
        if getattr(deck, 'uses_dom', lambda _: False)(ats):
            with patch.object(deck_browser, 'open_browser', guarded_reader):
                result = run()
        else:
            result = run()
        result.pop('final_url', None)
        save('outcome', result)
    except ValueError as exc:
        save('outcome', {'reason': str(exc)[:300]})
    except Exception as exc:
        save('outcome', {'error': type(exc).__name__, 'reason': 'exception'})
        raise

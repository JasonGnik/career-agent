"""Read a public application, then bind approved answers to the same rendered form."""
from contextlib import contextmanager
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import unquote, urlsplit

from playwright.sync_api import Error, sync_playwright

from .ats_schema import (ASHBY, BOARD, GREENHOUSE, LEVER, ApplicationForm, Posting,
                         parse_deck_posting as known_posting)
from .challenge import DESKTOP_WAIT_MS, desktop_browser, minimize, show_challenge
from .employer_network import employer_proxy
from .generic_fields import extract_fields

AGGREGATORS = ('linkedin.com', 'freehire.me', 'indeed.com', 'glassdoor.com', 'ziprecruiter.com')
DOM_HOSTS = {
    'icims.com': 'icims', 'smartrecruiters.com': 'smartrecruiters', 'taleo.net': 'taleo',
    'successfactors.com': 'successfactors', 'jobvite.com': 'jobvite', 'bamboohr.com': 'bamboohr',
    'ats.rippling.com': 'rippling', 'workable.com': 'workable', 'oraclecloud.com': 'oracle',
    'paylocity.com': 'paylocity',
}


def role_path(ats, path):
    segment = {'jobvite': 'job', 'workable': 'j'}.get(ats)
    if segment and (match := re.fullmatch(rf'/([^/]+/{segment}/[a-zA-Z0-9]+)(?:/apply)?/?', path)):
        return match[1]


def parse_deck_posting(url):
    """Only the review deck can inspect an unknown site. Finder still requires a known adapter."""
    posting = known_posting(url)
    if posting or not url:
        return posting
    try:
        link = urlsplit(url)
        host = link.hostname or ''
        if (link.scheme != 'https' or link.netloc != host or link.fragment or
                not re.fullmatch(r'(?:[a-z0-9-]+\.)+[a-z]{2,}', host) or
                host in {*GREENHOUSE, *LEVER, ASHBY} or 'myworkdayjobs.com' in host or
                host.endswith(('.internal', '.local', '.localhost')) or
                any(host == h or host.endswith('.' + h) for h in AGGREGATORS) or
                'gh_jid=' in link.query or re.search(r'[\\\s\x00-\x1f]', url) or
                any(unquote(part) in ('.', '..') for part in link.path.split('/'))):
            return None
    except ValueError:
        return None
    path = link.path.strip('/')
    if not path:
        return None
    ats = next((name for suffix, name in DOM_HOSTS.items() if host == suffix or host.endswith('.' + suffix)), 'custom')
    if ats == 'icims' and not re.fullmatch(r'jobs/\d+/(?:[^/]+/)?job', path):
        return None
    if ats == 'smartrecruiters' and not re.fullmatch(r'[^/]+/\d{6,}.*', path):
        return None
    if ats == 'custom' and re.fullmatch(r'job/[^/]+/\d{8,}', path):
        ats = 'successfactors'
    job_id = role_path(ats, link.path) or path + ('?' + link.query if link.query else '')
    return Posting(ats, host, job_id, host, original_url=url)


def application_link(page, posting):
    links = page.locator('a[href]').evaluate_all(r"""els=>els.filter(e=>
        /^(apply( now| for this (job|position))?|application|i['’]m interested)( »)?$/i.test(e.textContent.trim())
        || e.dataset.srTrack==='apply').map(e=>e.href)""")
    targets = {url for url in links if url.startswith('https://' + posting.host + '/')
               and url.split('#')[0] != page.url.split('#')[0]
               and not re.search('submit|finalize|withdraw', unquote(url), re.I)}
    if len(targets) == 1:
        return targets.pop()


def _open_posting(page, url):
    response = page.goto(url, wait_until='domcontentloaded', timeout=20000)
    if response and response.status in (403, 429):
        raise ValueError('The employer blocked the browser request. Open the job posting to continue.')
    if not response or response.status >= 400:
        raise ValueError('The employer did not open this posting. Open the job posting to check availability.')


def locate(page, posting, *, expected_source=None):
    url = posting.apply_url
    short = re.fullmatch(r'https://apply\.workable\.com/(j/[A-Za-z0-9]+)/?', url)
    if short:
        _open_posting(page, url)
        url = page.url
        if not re.fullmatch(rf'https://apply\.workable\.com/{BOARD}/{short[1]}/?', url):
            raise ValueError('The employer redirected to another page. Check the posting before continuing.')
    link = urlsplit(url)
    role = role_path(posting.ats, link.path)
    if role and link.path.strip('/') == role:
        suffix = '/apply/' if posting.ats == 'workable' else '/apply'
        url = link._replace(path='/' + role + suffix).geturl()
    if short and expected_source is not None and url != expected_source:
        raise ValueError('The saved posting address changed. Prepare this card again.')
    for hop in range(2):
        _open_posting(page, url)
        until = monotonic() + 5
        while True:
            if page.url.split('#')[0] != url.split('#')[0]:
                raise ValueError('The employer redirected to another page. Check the posting before continuing.')
            matches = []
            for frame in page.frames:
                if frame.url.startswith('https://' + posting.host + '/') and (fields := extract_fields(frame)):
                    matches.append((frame, fields))
            if len(matches) > 1:
                raise ValueError('Several application forms are visible. Open the posting to choose one.')
            if matches:
                frame, fields = matches[0]
                page.wait_for_timeout(350)
                if fields == extract_fields(frame) and frame.url.startswith('https://' + posting.host + '/'):
                    if (page.url.split('#')[0] != url.split('#')[0] or (short and frame.url != url) or
                            (role and role_path(posting.ats, urlsplit(frame.url).path) != role)):
                        raise ValueError('The form does not match this posting. Open the posting to check the role.')
                    return frame, ApplicationForm(ats=posting.ats, board=posting.board, job_id=posting.job_id,
                        apply_url=posting.apply_url, source_url=frame.url, title=page.title(), fields=fields)
            if not matches and not hop and not role and (target := application_link(page, posting)):
                url = target
                break
            if monotonic() > until:
                if page.locator('input[type=password]:visible, input[autocomplete=one-time-code]:visible').count():
                    raise ValueError('The employer needs you to sign in or enter a code. Open the job posting to continue.')
                raise ValueError('No application questions appeared. Open the job posting to continue in your browser.')
            page.wait_for_timeout(250)
    raise ValueError('The employer did not show an application form.')


@contextmanager
def guarded_page(*, headed=False):
    from . import deck_browser

    with employer_proxy() as proxy, sync_playwright() as pw:
        if headed:
            browser, context = pw.chromium.launch(headless=False), None
        else:
            browser, context = deck_browser.open_browser(pw, live=False)
        try:
            context = context or browser.new_context(service_workers='block', accept_downloads=False, proxy=proxy)
            context.route_web_socket('**/*', lambda ws: ws.close())

            def read_only(route):
                req = route.request
                parts = urlsplit(req.url)
                if (req.method != 'GET' or parts.scheme != 'https' or parts.netloc != parts.hostname or
                        re.search(r'/(submit|finalize)|[?&](action=)?(submit|finalize)', unquote(req.url), re.I)):
                    return route.abort()
                route.fallback()

            context.route('**/*', read_only)
            page = context.new_page()
            if headed:
                minimize(page)
            page.set_default_timeout(4000)
            yield page
        finally:
            browser.close()


def read_application(posting):
    try:
        with guarded_page() as page:
            return locate(page, posting)[1]
    except Error:
        raise ValueError('The employer page did not load. Open the job posting in your browser or retry.') from None


def _offline(page):
    # No request, including GET autosaves, can carry applicant data out of this preview.
    page.context.route('**/*', lambda route: route.abort())
    page.context.set_offline(True)


def survey_application(posting, profile, files, job, rows=(), *, model=None, interview=None, expected_source=None):
    """Walk every reachable page and return the questions the review card must show."""
    from .generic_walk import walk

    with guarded_page() as page:
        locate(page, posting, expected_source=expected_source)
        _offline(page)
        result = walk(page, posting, profile, files, job, rows, collect=True,
                      model=model, interview=interview)
    if 'sign in' in result['reason'] or 'enter a code' in result['reason']:
        raise ValueError(result['reason'])
    if not result['fields']:
        raise ValueError(result['reason'] or 'No application questions appeared.')
    return result['fields'], result['proposals']


def _answer(draft, key, raw_id):
    answer = draft.answers.get(key) or draft.answers.get(raw_id)
    if answer is None:
        return None
    return answer if hasattr(answer, 'value') else None


def _readback(form, draft, walked, hashes):
    from .generic_walk import card_id, matches_answer

    rows = []
    namespaced = any(':' in field.id for field in form.fields)
    fields = {field.id: field for field in form.fields}
    for index, page in enumerate(walked['pages']):
        for row in page['readback']:
            key = card_id(index, row['id']) if namespaced else row['id']
            field = fields.get(key) or fields.get(row['id'])
            answer = _answer(draft, key, row['id'])
            good = False
            if field and answer and answer.value:
                if field.file_upload:
                    good = bool(row.get('sha256') and row['sha256'] == hashes.get(answer.value))
                else:
                    good = matches_answer(field, row.get('raw_value'), answer.value)
            rows.append(dict(id=key, label=row['label'], value=row.get('raw_value'),
                             sha256=row.get('sha256'), status='filled' if good else 'unverified'))
    return rows


def prove(page, form, draft, files, hashes, result):
    from . import deck_browser
    from .generic_walk import walk

    posting = parse_deck_posting(form.apply_url)
    if not posting or posting.ats != form.ats:
        raise ValueError('The saved posting address changed. Prepare this card again.')
    locate(page, posting, expected_source=form.source_url)
    _offline(page)
    walked = walk(page, posting, {}, files, {}, approved=draft.answers, expected=form.fields)
    result['readback'] = _readback(form, draft, walked, hashes)
    if walked['status'] != 'review':
        raise ValueError(walked['reason'])
    by_id = {field.id: field for field in form.fields}
    missing = next((row for row in result['readback']
                    if row['status'] != 'filled' and (
                        by_id[row['id']].required or (_answer(draft, row['id'], row['id'])
                                                      and _answer(draft, row['id'], row['id']).value))), None)
    if missing and by_id[missing['id']].file_upload:
        raise ValueError('The employer did not confirm the attachment. Open the posting to check the file.')
    if missing:
        raise ValueError(f'Could not verify {missing["label"][:90] or "a question"}. Open the posting to check it.')
    if deck_browser.blocker(page):
        raise ValueError('The employer requires a login or human check. Open the posting to continue.')
    result.update(status='dry_run_filled', reason='Verified the fields and reached Submit. Nothing was sent.')


def fill_application(form, draft, files, hashes, screenshot, result, *, authorized, event):
    from . import deck_browser

    headed = authorized and desktop_browser()
    placeholders = deck_browser.dry_run_placeholder_files()
    result['attachment_mode'] = 'original' if authorized else ('placeholder' if placeholders else 'skipped')
    try:
        with TemporaryDirectory(dir=screenshot.parent) as folder, guarded_page(headed=headed) as page:
            if not authorized:
                draft, files, hashes = deck_browser.dry_run_attachments(form, draft, Path(folder), placeholders)
            try:
                prove(page, form, draft, files, hashes, result)
            except ValueError as exc:
                result['reason'] = str(exc)
            page.screenshot(path=screenshot)
            if headed and result['status'] == 'needs_manual':
                show_challenge(page)
                if event:
                    event('preview_open', reason=result['reason'] +
                          ' The preview stays open for five minutes. Sending is disabled.')
                try:
                    page.wait_for_event('close', timeout=DESKTOP_WAIT_MS)
                except Error:
                    pass
    except Error:
        result.update(status='needs_manual', reason='The employer page stopped responding. Open the posting to finish.')
    return result

"""Read a public application, then bind approved answers to the same rendered form."""
from contextlib import contextmanager
from pathlib import Path
import ipaddress
import re
import socket
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import unquote, urlsplit

from playwright.sync_api import Error, sync_playwright

from .ats_schema import (ASHBY, GREENHOUSE, LEVER, ApplicationForm, Posting,
                         parse_deck_posting as known_posting)
from .challenge import DESKTOP_WAIT_MS, desktop_browser, minimize, show_challenge
from .generic_fields import extract_fields, submit_button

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


def locate(page, posting):
    url = posting.apply_url
    link = urlsplit(url)
    role = role_path(posting.ats, link.path)
    if role and link.path.strip('/') == role:
        suffix = '/apply/' if posting.ats == 'workable' else '/apply'
        url = link._replace(path='/' + role + suffix).geturl()
    for hop in range(2):
        response = page.goto(url, wait_until='domcontentloaded', timeout=20000)
        if response and response.status in (403, 429):
            raise ValueError('The employer blocked the browser request. Open the job posting to continue.')
        if not response or response.status >= 400:
            raise ValueError('The employer did not open this posting. Open the job posting to check availability.')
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
                    if (page.url.split('#')[0] != url.split('#')[0] or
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

    with sync_playwright() as pw:
        if headed:
            browser, context = pw.chromium.launch(headless=False), None
        else:
            browser, context = deck_browser.open_browser(pw, live=False)
        try:
            context = context or browser.new_context(service_workers='block', accept_downloads=False)
            context.route_web_socket('**/*', lambda ws: ws.close())
            allowed_hosts = set()

            def read_only(route):
                req = route.request
                parts = urlsplit(req.url)
                if (req.method != 'GET' or parts.scheme != 'https' or parts.netloc != parts.hostname or
                        re.search(r'/(submit|finalize)|[?&](action=)?(submit|finalize)', unquote(req.url), re.I)):
                    return route.abort()
                if parts.hostname not in allowed_hosts:
                    try:
                        addresses = socket.getaddrinfo(parts.hostname, 443, type=socket.SOCK_STREAM)
                    except OSError:
                        return route.abort()
                    if not addresses or not all(public_address(a[4][0]) for a in addresses):
                        return route.abort()
                    allowed_hosts.add(parts.hostname)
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


def public_address(address):
    return ipaddress.ip_address(address).is_global


def reveal_review(frame):
    """Advance a local step only when the form has a separate hidden final action."""
    return frame.evaluate(r"""() => {
        const owners = new Set([...document.querySelectorAll('[data-career-field]')].map(e => e.form));
        if (owners.size !== 1) return false;
        const [form] = owners;
        if (!form) return false;
        const buttons = [...form.elements].filter(e => e.matches('button,input[type=submit]'));
        const finals = buttons.filter(e => e.type === 'submit' &&
            /^(?:send application|submit(?: application)?)(?:\s|$)/i.test((e.textContent || e.value).trim()));
        if (finals.length !== 1 || finals[0].getClientRects().length) return false;
        const next = buttons.filter(e => e.matches('button[type=button]:enabled') && e.getClientRects().length
            && /^next(?: step)?(?:\s*[→›»])?$/i.test(e.innerText.trim())
            && !/submit|apply|send|finish|complete/i.test([e.id, e.name, e.value, e.ariaLabel, e.title].join(' ')));
        if (next.length !== 1) return false;
        next[0].click();
        return true;
    }""")


def prove(page, form, draft, files, hashes, result):
    from . import deck_browser
    from .ats_filler import fill_fields, has_invalid_controls, readback

    posting = parse_deck_posting(form.apply_url)
    if not posting or posting.ats != form.ats:
        raise ValueError('The saved posting address changed. Prepare this card again.')
    frame, current = locate(page, posting)
    if current != form:
        raise ValueError('The employer changed the form. Prepare this card again.')
    # No request, including GET autosaves, can carry applicant data out of this preview.
    page.context.route('**/*', lambda route: route.abort())
    page.context.set_offline(True)
    bound = form.model_copy(update={'apply_url': frame.url.split('#')[0]})
    report = fill_fields(frame, bound, draft, files, file_hashes=hashes)
    page.wait_for_timeout(400)

    def verify_step():
        after = {field.id: field for field in extract_fields(frame)}
        observed = {row['id']: row for row in readback(frame, form)}
        verified = deck_browser.verified_fields(form, draft, observed, report['verified_values'], hashes, None)
        rows = []
        for field in form.fields:
            if after.get(field.id) != field:
                verified.discard(field.id)
            row = observed.get(field.id, {})
            rows.append(dict(id=field.id, label=field.label, value=row.get('raw_value'),
                             sha256=row.get('sha256'), status='filled' if field.id in verified else 'unverified'))
        if frame.url != form.source_url or list(after.values()) != form.fields:
            if result['readback']:
                raise ValueError('The next step changed the questions. Open the posting to finish.')
            result['readback'] = rows
            raise ValueError('The employer changed the form. Open the posting to check the new questions.')
        result['readback'] = rows
        return verified

    good = verify_step()
    if (not submit_button(frame) and not report['failures'] and not report['missing_required']
            and all(f.id in good for f in form.fields if f.required or draft.answers[f.id].value)
            and not deck_browser.blocker(page) and not has_invalid_controls(frame, form, report['verified_values'])
            and reveal_review(frame)):
        page.wait_for_timeout(500)
        good = verify_step()
    missing = next((f for f in form.fields if f.id not in good), None)
    if missing and missing.file_upload:
        raise ValueError('The employer did not confirm the attachment. Open the posting to check the file.')
    if missing:
        raise ValueError(f'Could not verify {missing.label[:90] or "a question"}. Open the posting to check it.')
    if not any(f.file_upload for f in form.fields) and frame.get_by_text(
            re.compile(r'^(?:add|upload|attach) (?:your )?(?:resume|résumé|cv|cover letter)\s*\*$', re.I)
    ).filter(visible=True).count():
        raise ValueError('The employer needs an attachment in a separate window. Open the posting to add it.')
    if (has_invalid_controls(frame, form, report['verified_values']) or
            frame.locator('[aria-invalid=true]:visible,[role=alert]:visible').count()):
        raise ValueError('The employer flagged an answer. Open the posting to check the highlighted fields.')
    if deck_browser.blocker(page):
        raise ValueError('The employer requires a login or human check. Open the posting to continue.')
    button = submit_button(frame)
    if not button or not button.is_enabled():
        raise ValueError('The final Submit button is missing or disabled. Open the posting to finish.')
    button.scroll_into_view_if_needed()
    if not button.evaluate('''e => {
        const rect = e.getBoundingClientRect();
        const hit = e.getRootNode().elementFromPoint(rect.x + rect.width/2, rect.y + rect.height/2);
        return e.contains(hit);
    }'''):
        raise ValueError('Something is covering Submit. Open the posting to check the form.')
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

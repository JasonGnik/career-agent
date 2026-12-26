"""Candidate-account wizards stop at a verified review screen, even in a live deck."""
from contextlib import contextmanager
import hashlib
from importlib import import_module
from importlib.util import find_spec
import os
from pathlib import Path
import re
import socket
from urllib.parse import unquote, urljoin, urlsplit

from playwright.sync_api import Error, sync_playwright

from . import challenge
from .ats_drafting import Draft
from .ats_schema import ApplicationForm, FormField, coverage
from .generic_application import parse_deck_posting, public_address
from .generic_fields import extract_fields, submit_button
from .signin_pacing import SignInPace
from .verification_inbox import VerificationInbox
from .workday_accounts import WorkdayAccount


EMAIL = 'candidate_email'
MASK = ('input[type=password],input[autocomplete=one-time-code],input[id^="pin-code-"],input[id*="otp" i],'
        'input[name*="verification" i],input[maxlength="1"]')


def adapter(posting):
    if posting.ats == 'custom':
        from . import candidate_login
        return candidate_login if candidate_login.supported(posting) else None
    if posting.ats not in ('icims', 'oracle', 'taleo', 'successfactors'):
        return None
    name = f'{__package__}.gate_{posting.ats}'
    if not find_spec(name):
        return None
    gate = import_module(name)
    if posting.ats == 'icims':
        supported = gate.step(posting.apply_url, posting) == 'job'
    elif posting.ats == 'successfactors':
        url = urlsplit(posting.apply_url)
        supported = posting.host in gate.TENANTS and re.fullmatch(r'/job/[^/]+/[0-9]+/?', url.path) and not url.query
    else:
        supported = gate.requisition(posting)
    return gate if supported else None


def draft_only():
    from .deck_browser import submit_enabled
    return os.getenv('CAREER_CANDIDATE_DRAFT_ONLY', os.getenv('CAREER_DESKTOP')) == '1' and not submit_enabled()


def prepare(posting, *, login_detected=False):
    from .deck_browser import submit_enabled
    if posting.ats == 'custom' and not login_detected:
        return None
    if not (draft_only() or submit_enabled()) or not adapter(posting):
        return None
    notice = ('Apply opens the employer’s candidate portal and may create an account or save a draft. '
              'Questions behind sign-in appear there. You finish submission on the employer site.')
    email = FormField(id=EMAIL, name='email', type='email', raw_type='email', control_id='account-gate', label='Email',
                      required=True, description=notice)
    return ApplicationForm(ats=posting.ats, board=posting.board, job_id=posting.job_id, title=posting.host,
                           source_url=posting.apply_url, apply_url=posting.apply_url, fields=[email], risk_flags=[notice])


def is_gate(form):
    return bool(form.fields and form.fields[0].id == EMAIL and form.fields[0].control_id == 'account-gate'
                and form.ats in ('oracle', 'taleo', 'successfactors', 'icims', 'custom'))


@contextmanager
def local_account(root, posting, email):
    account = WorkdayAccount(root, posting.host, email)
    with account.signing_in():
        yield account


def protect(context, gate, posting, email):
    trusted = set() if posting.ats == 'custom' else {posting.host}
    if posting.ats == 'oracle':
        trusted.add('static.oracle.com')
    if posting.ats == 'successfactors':
        trusted.add(gate.TENANTS[posting.host][0])
        trusted.update({'performancemanager.successfactors.eu', 'performancemanager4.successfactors.com',
                        'rmkcdn.successfactors.com'})

    def route_request(route):
        request = route.request
        try:
            url = urlsplit(request.url)
            if (url.scheme != 'https' or url.netloc != url.hostname or
                    re.search(r'/(submit|finalize|completesubmission)|[?&](action=)?(submit|finalize)',
                              unquote(request.url), re.I)):
                return route.abort()
            if url.hostname not in trusted:
                records = socket.getaddrinfo(url.hostname, 443, type=socket.SOCK_STREAM)
                if not records or not all(public_address(record[4][0]) for record in records):
                    return route.abort()
                trusted.add(url.hostname)
            widget = (request.method == 'POST' and url.hostname in (posting.host, 'challenges.cloudflare.com')
                      and url.path.startswith('/cdn-cgi/challenge-platform/') and not request.is_navigation_request())
            if request.method in ('GET', 'HEAD', 'OPTIONS'):
                return route.continue_()
            args = (email,) if posting.ats in ('oracle', 'taleo', 'successfactors') else ()
            methods = ('POST', 'PATCH', 'PUT') if posting.ats == 'successfactors' else ('POST',)
            if not widget and (request.method not in methods or not gate.allowed_write(request, posting, *args)):
                return route.abort()
            options = {'headers': {'accept-encoding': 'identity'}} if posting.ats == 'taleo' else {}
            try:
                response = route.fetch(max_redirects=0, **options)
            except Error as exc:
                if posting.ats == 'taleo' and (dest := gate.redirect(exc, request, posting)):
                    return route.fulfill(status=302, headers={'location': dest}, body='')
                return route.abort()
            try:
                if 300 <= response.status < 400:
                    dest = urlsplit(urljoin(request.url, response.headers.get('location', '')))
                    if (response.status not in (302, 303) or dest.scheme != 'https' or dest.netloc != url.netloc
                            or re.search('submit|finalize', unquote(dest.geturl()), re.I)):
                        return route.abort()
                return route.fulfill(response=response)
            finally:
                response.dispose()
        except (Error, OSError, TypeError, ValueError):
            return route.abort()
    context.route_web_socket('**/*', lambda ws: ws.close())
    context.route('**/*', route_request)


class Handoff(ValueError):
    pass


class Wizard:
    def __init__(self, store, scope, card, form, event, observe):
        from . import apply_deck as deck
        self.store, self.scope, self.card, self.form = store, scope, card, form
        self.event, self.observe = event, observe
        self.posting = parse_deck_posting(form.apply_url)
        self.profile, _, self.cfg = deck.load_profile(store, scope, ats=form.ats)
        candidate = deck.review_profile(store, scope)
        self.evidence = candidate[2] if candidate else {}
        self.disclosures = self.evidence.get('disclosures', {})
        self.files = {k: Path(v) for k, v in card['files'].items()}
        self.hashes = card['hashes']
        self.rows = []
        self.gaps = {}
        self.finished = False
        self.discovered = {}

    def stop(self, reason):
        raise Handoff(reason)

    def challenge(self):
        if challenge.challenged(self.page):
            if not challenge.desktop_browser():
                self.event('needs_captcha', reason=challenge.HEADLESS_CHALLENGE)
                self.stop(challenge.HEADLESS_CHALLENGE)
            challenge.show_challenge(self.page)
            self.event('needs_captcha', reason=challenge.INSTRUCTIONS, can_focus=True)
            challenge.wait_for_clearance(self.page, challenge.DESKTOP_WAIT_MS, event=self.event)
            self.event('captcha_cleared')

    def draft(self, fields, title, *, prepare=None):
        from . import apply_deck as deck
        self.challenge()
        ids = {f.id for f in fields}
        if not fields or EMAIL in ids or len(ids) != len(fields):
            self.stop('Could not identify the application questions on this page.')
        self.title = title
        form = self.form.model_copy(update={'fields': fields, 'title': title})
        candidate = deck.review_profile(self.store, self.scope)
        answers, _ = deck.draft_answers(self.store, self.scope, form, self.card['job'], self.profile,
                                        {k: v.name for k, v in self.files.items()}, self.cfg,
                                        deck.profile_summary(self.store, self.scope)['facts'], authorized=True)
        values = {key: a.model_dump() for key, a in answers.items()}
        staged = dict(answers=values, flags=[], job=self.card['job'])
        deck.complete_review(form, staged, self.card['job'], candidate, False)
        if prepare:
            prepare(values)
        for field in fields:
            saved = self.card.get('answers', {}).get(field.id, {})
            if saved.get('source') == 'job_answer' and field in self.form.fields[1:]:
                values[field.id] = saved
        draft = Draft(answers=values, **coverage(fields, {k for k,a in values.items() if a['value']}))
        gaps = deck.missing(form, values)
        if gaps:
            self.observe(self.page, title, fields, draft, [], gaps)
            label = next((f.label for f in fields if any(f.id in group for group in gaps)), 'a required question')
            reason = f'Needs review. The employer requires an answer for “{label[:130]}”.'
            retained = [f for f in self.form.fields if f.id not in values]
            review = self.form.model_copy(update={'fields': retained + fields})
            self.gaps = dict(form=review.model_dump(), answers={**self.card['answers'], **values},
                             missing=gaps, flags=[reason, *staged['flags']], status='needs_you',
                             accepted_at=None, apply_run_id=None)
            self.stop(reason)
        return draft

    def report(self, fields, draft, rows):
        self.observe(self.page, self.title, fields, draft, rows, [])
        self.rows.extend(rows)
        good = {row['id'] for row in rows if row['status'] == 'filled'}
        for field in fields:
            if (field.required or draft.answers[field.id].value) and field.id not in good:
                self.stop(f'Could not verify “{field.label[:90]}” on the employer page.')

    def fill(self, frame, title):
        from .ats_filler import fill_fields, has_invalid_controls, readback
        from .deck_browser import verified_fields
        fields = extract_fields(frame)
        draft = self.draft(fields, title)
        bound = self.form.model_copy(update={'fields':fields, 'apply_url':frame.url.split('#')[0]})
        options = {}
        if self.posting.ats == 'oracle' and not submit_button(frame):
            button = frame.locator(adapter(self.posting).NEXT).filter(has_text=re.compile(r'^\s*Next\s*$', re.I))
            if button.count() == 1:
                options['wizard_next'] = button
        result = fill_fields(frame, bound, draft, self.files, file_hashes=self.hashes, **options)
        self.page.wait_for_timeout(400)
        self.challenge()
        if fields != extract_fields(frame):
            self.stop('The employer changed the questions after filling.')
        observed = {row['id']: row for row in readback(frame, bound)}
        good = verified_fields(bound, draft, observed, result['verified_values'], self.hashes, None)
        rows = [dict(id=f.id, label=f.label, value=observed.get(f.id, {}).get('raw_value'),
                     sha256=observed.get(f.id, {}).get('sha256'), status='filled' if f.id in good else 'unverified')
                for f in fields]
        self.report(fields, draft, rows)
        if has_invalid_controls(frame, bound, result['verified_values']):
            self.stop('The employer highlighted an invalid answer.')

    def finish(self, frame, *, final=None):
        self.challenge()
        if not self.rows or not any(r['status'] == 'filled' for r in self.rows):
            self.stop('The application has no verified answers.')
        if frame.locator(':invalid:visible,[aria-invalid=true]:visible,input[type=password]:visible,'
                         'input[autocomplete=one-time-code]:visible,[role=alert]:visible').count():
            self.stop('Check the fields highlighted by the employer before submitting.')
        button = final if final is not None else submit_button(frame)
        if not button or button.count() != 1 or not button.is_visible() or not button.is_enabled():
            self.stop('The final Submit button is missing or disabled.')
        button.scroll_into_view_if_needed()
        if not button.evaluate("""e => {
          const b = e.getBoundingClientRect();
          return e.contains(e.getRootNode().elementFromPoint(b.x + b.width / 2, b.y + b.height / 2));
        }"""):
            self.stop('Something is covering the final Submit button.')
        self.finished = True

    def handoff_walk(self):
        """Keep the approved application in the same tab as sign-in."""
        from . import apply_deck as deck
        from .generic_walk import walk

        self.challenge()
        start = self.page.url
        saved = self.card.get('answers', {})
        reviewed = any(':' in key for key in saved)
        if not reviewed:
            from .generic_model import live_model
            interview = self.evidence.get('interview', {})
            result = walk(self.page, self.posting, self.profile, self.files, self.card['job'], collect=True,
                          model=live_model(self.store, self.scope, self.card.get('prep_run_id')),
                          interview=interview, rows=self.evidence.get('rule_rows', ()))
            if result['status'] == 'needs_manual' and (
                    'sign in' in result['reason'] or 'code' in result['reason']):
                self.stop(result['reason'])
            if not result['fields']:
                self.stop(result['reason'] or 'No application questions appeared.')
            gate = [field for field in self.form.fields if field.control_id == 'account-gate']
            form = self.form.model_copy(update={'fields': [*gate, *result['fields']]})
            if self.card.get('accepted_at') and result['status'] == 'review' and result['pages']:
                from .generic_application import _readback
                from .generic_walk import card_id

                values = dict(saved)
                drafted = {}
                for index, page in enumerate(result['pages']):
                    for key, answer in page['answers'].items():
                        drafted[card_id(index, key)] = answer
                        value = answer.model_dump()
                        fact = answer.source.removeprefix('profile.interview.')
                        if answer.source != 'job_answer' and fact not in (interview or {}):
                            value['needs_review'] = True
                        values[card_id(index, key)] = value
                self.discovered = dict(form=form.model_dump(), answers=values)
                draft = Draft(answers=drafted, **coverage(result['fields'], {k for k, a in drafted.items() if a.value}))
                self.rows.extend(_readback(form, draft, result, self.hashes))
                verified = {row['id'] for row in self.rows if row['status'] == 'filled'}
                if any(f.id not in verified and (f.required or values[f.id]['value'])
                       for f in result['fields'] if f.type != 'hidden'):
                    self.stop('Check the highlighted application answers before continuing.')
                self.finished = True
                return
            answers, _ = deck.draft_answers(
                self.store, self.scope, form, self.card['job'], self.profile,
                {key: path.name for key, path in self.files.items()}, self.cfg,
                deck.profile_summary(self.store, self.scope)['facts'])
            values = {key: answer.model_dump() for key, answer in answers.items()}
            for field in gate:
                values[field.id].update(saved.get(field.id, {}))
            staged = dict(answers=values, flags=[], job=self.card['job'])
            deck.complete_review(form, staged, self.card['job'], deck.review_profile(self.store, self.scope), False)
            deck.retain_proposals(staged['answers'], result['proposals'])
            reason = 'Review the drafted answers before filling.'
            self.gaps = dict(form=form.model_dump(), answers=staged['answers'],
                             missing=deck.missing(form, staged['answers']), flags=[reason, *staged['flags']],
                             status='needs_you', accepted_at=None, apply_run_id=None)
            self.stop(reason)
        expected = [field for field in self.form.fields if field.control_id != 'account-gate']
        result = walk(self.page, self.posting, self.profile, self.files, self.card['job'],
                      approved=saved, expected=expected)
        if result['status'] != 'review':
            if 'added questions' in result['reason']:
                self.card = dict(self.card, answers={key: value for key, value in saved.items() if ':' not in key})
                self.page.goto(start, wait_until='domcontentloaded')
                return self.handoff_walk()
            self.stop(result['reason'])
        self.rows.extend(row for page in result['pages'] for row in page['readback'])
        self.finished = True


def run(store, scope, card, form, shot, event, *, account_for=local_account, mail=None,
        observe=lambda *args: None):
    from .deck_browser import submit_enabled
    flow = Wizard(store, scope, card, form, event, observe)
    posting = flow.posting
    email = flow.profile.get('email')
    if (not posting or posting.ats != form.ats or not is_gate(form) or not (gate := adapter(posting))
            or not email or email != card['answers'][EMAIL]['value'] or card.get('automatic') or card.get('offline')
            or card['status'] != 'filling' or not card.get('accepted_at')
            or not (draft_only() or (card.get('authorized_submit') and submit_enabled()))):
        raise ValueError('Review this candidate account and email before opening the employer portal.')
    for key, path in flow.files.items():
        if (path.is_symlink() or not path.resolve().is_relative_to(store.app_path.parent.resolve())
                or hashlib.sha256(path.read_bytes()).hexdigest() != flow.hashes.get(key)):
            raise ValueError('The selected attachment changed. Review this application again.')
    root = store.app_path.parent
    flow.inbox = VerificationInbox(mail or root, event=event)
    result = dict(status='needs_manual', submit_clicked=False, readback=flow.rows, authorized_submit=False,
                  reason='The employer did not open the expected application step.')
    with sync_playwright() as pw, pw.chromium.launch(headless=not challenge.desktop_browser()) as browser:
        ctx = browser.new_context(service_workers='block', accept_downloads=False)
        protect(ctx, gate, posting, email)
        page = flow.page = ctx.new_page()
        page.set_default_timeout(8000)
        try:
            pace = SignInPace(root, posting.host)
            page.on('response', pace.observe)
            pace.open(page, posting.apply_url)
            flow.challenge()
            with account_for(root, posting, email) as flow.account:
                gate.run(flow)
            if flow.finished:
                result.update(status='dry_run_filled', reason='Verified the application at final review. Nothing submitted.')
        except Handoff as exc:
            result.update(reason=str(exc), **flow.gaps)
        except Error:
            result.update(reason='The employer page failed to load or respond. Check the posting in your browser.')
        finally:
            result.update(flow.discovered)
            if pace.limited and not flow.finished and '429' not in result['reason']:
                result['reason'] = 'Employer rate limit (HTTP 429). Wait before retrying sign-in.'
            try:
                page.wait_for_timeout(350)
                page.screenshot(path=shot, full_page=True, timeout=5000, mask=[frame.locator(MASK) for frame in page.frames])
            except Error:
                pass
    return result

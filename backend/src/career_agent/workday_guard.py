"""Allow Workday draft saves and one explicitly armed finalize for the reviewed draft."""
import re
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import Error as PlaywrightError

from .ats_schema import parse_deck_posting
from .deck_browser import submit_enabled
from .store import now
from .verification_inbox import approved_workday_link


GUARD = r"""(() => {
  if (location.hostname === 'challenges.cloudflare.com') return;
  const visible = e => !!e.getClientRects().length;
  const text = e => (e.innerText || e.value || e.getAttribute('aria-label') || '').trim();
  window.__workdayReview = () => {
    const markers = document.querySelectorAll('[data-automation-id="applyFlowReviewPage"],h1,h2,[role="heading"],[aria-current="step"],[data-automation-id="progressBarActiveStep"]');
    return [...markers].some(e => visible(e) && (e.matches('[data-automation-id="applyFlowReviewPage"]')
      || /^(?:step \d+ of \d+[:\s]+)?review(?: application)?$/i.test(text(e))
      || (e.matches('[data-automation-id="progressBarActiveStep"]') && /\breview\b/i.test(text(e)))));
  };
  const blocked = () => window.__workdayReview();
  if (navigator.sendBeacon) {
    const nativeBeacon = navigator.sendBeacon.bind(navigator);
    navigator.sendBeacon = (...args) => (blocked() ? false : nativeBeacon(...args));
  }
  const stop = e => { e.preventDefault(); e.stopImmediatePropagation(); };
  document.addEventListener('click', e => {
    const b = e.target.closest?.('button,a,input[type=submit],[role=button]');
    if (b && window.__workdayReview() && /^(back|previous)$/i.test(text(b))) return;
    if (b && b === window.__careerSubmitButton && window.__workdayReview()) return;
    if (window.__workdayReview() || (b && [text(b), b.getAttribute('aria-label') || ''].some(s => /^submit\b/i.test(s)))) stop(e);
  }, true);
  document.addEventListener('submit', e => {
    if (e.submitter && e.submitter === window.__careerSubmitButton && window.__workdayReview()) return;
    if (window.__workdayReview() || !e.submitter ||
      !/^(create account|sign in|save and continue|next)$/i.test(text(e.submitter))) stop(e);
  }, true);
})();"""

_DRAFT_SECTION = (
    r'initialize|name|names|address|emailaddress|phonenumber|previousworker|source|workexperiences|educations|'
    r'webaddresses|socials|skills|languages|certifications|resume|resumeattachments|additionalattachments|'
    r'questionnaireresponse|uspersonalinfo|nonuspersonalinfo|selfidentify|termsandconditions|termslockmoment'
)
TRANSIENT_HTTP = {500, 502, 503, 504}
RETRY_DELAYS = (3, 7)
TRANSIENT_NETWORK = {'net::ERR_TIMED_OUT', 'net::ERR_CONNECTION_TIMED_OUT', 'net::ERR_CONNECTION_RESET',
                     'net::ERR_CONNECTION_CLOSED', 'net::ERR_EMPTY_RESPONSE'}


class WorkdayGuard:
    def __init__(self, context, page, form, draft_id=None, *, allow_finalize=True):
        self.page = page
        self.origin = urlsplit(form.apply_url)
        posting = parse_deck_posting(form.apply_url)
        self.trusted_posting = bool(posting and posting.ats == 'workday' and posting.source_url == form.source_url
                                    and posting.board == form.board and posting.job_id == form.job_id)
        self.site = re.escape(form.board)
        self.job = re.escape(form.job_id)
        self.req = re.escape(form.job_id.rsplit('/', 1)[-1])
        self.tenant = re.escape(urlsplit(form.source_url).hostname.split('.')[0])
        self.application_path = re.compile(
            rf'/wday/(?:cxs|calypso/cxs/jobapplication)/{self.tenant}/jobapplication/([\w-]+)/([^/]+)(?:/[0-9a-f]{{32}})?')
        self.allow_finalize = allow_finalize
        self.locked = False
        self.draft_id = draft_id
        self.observed_draft = False
        self.creation_sent = False
        self.resuming = bool(draft_id)
        self.transient_failure = None
        self.saved_sections = set()
        self.failed_sections = set()
        self.armed = self.sent = False
        self.dispatched_at = None
        self.receipt = None
        self.finalize_answered = False
        self.replacing_attachment = False
        self.auth_action = None
        self.auth_sent = False
        self.registration_conflict = False
        self.registration_login_redirect = False
        self.reserve_registration = None
        self.verification_url = None
        self.verifying_link = False
        self.finalize_blocked = 0
        context.add_init_script(GUARD)
        context.route('**/*', self.route)
        context.route_web_socket('**/*', lambda socket: socket.close())
        page.on('response', self.observe_response)
        page.on('requestfailed', self.observe_failure)
        # Playwright routes the first request in a redirect chain. Check the response
        # before Chromium follows a navigation redirect or can replay a write.
        self.session = context.new_cdp_session(page)
        self.session.on('Fetch.requestPaused', self.check_redirect)
        self.session.send('Fetch.enable', {'patterns': [
            {'urlPattern': f'{self.origin.scheme}://{self.origin.netloc}/*', 'requestStage': 'Response'},
        ]})

    def same_origin(self, target):
        return (target.scheme, target.netloc) == (self.origin.scheme, self.origin.netloc)

    def check_redirect(self, event):
        params = {'requestId': event['requestId']}
        if 'responseErrorReason' in event:
            self.session.send('Fetch.continueRequest', params)
            return
        request = event['request']
        method = request['method']
        status = event['responseStatusCode']
        document = event.get('resourceType') == 'Document'
        destinations = [header['value'] for header in event.get('responseHeaders', [])
                        if header['name'].lower() == 'location']
        if status in (301, 302, 303, 307, 308) and destinations and (document or method not in ('GET', 'HEAD', 'OPTIONS')):
            target = urlsplit(request['url'])
            try:
                dest = urlsplit(urljoin(request['url'], destinations[0]))
            except ValueError:
                self.session.send('Fetch.failRequest', {**params, 'errorReason': 'BlockedByClient'})
                return
            auth_path = rf'/(?:[a-z]{{2}}-[A-Z]{{2}}/)?{self.site}'
            auth_redirect = method == 'POST' and status in (302, 303) and re.fullmatch(
                auth_path + r'/(?:login|register)', target.path)
            # Keep unrecognized login redirects blocked. The account may be awaiting activation.
            if (auth_redirect and status == 303 and not document and self.auth_action == 'register'
                    and self.auth_sent and target.path.endswith('/register') and not self.locked
                    and len(destinations) == 1 and self.same_origin(dest)
                    and re.fullmatch(auth_path + r'/login/[a-zA-Z]+/?', dest.path)):
                self.registration_login_redirect = True
            if len(destinations) != 1 or self.locked or not self.same_origin(dest) or not (
                    (method == 'GET' or auth_redirect) and self.navigation(dest.path)
                    or auth_redirect and not document and re.fullmatch(auth_path + r'/userHome/?', dest.path)
                    or self.verifying_link and document and method == 'GET' and status == 303
                    and approved_workday_link(request['url'], self.origin)
                    and re.fullmatch(auth_path + r'/login/ok/?', dest.path)
                    or target.path.startswith('/cdn-cgi/challenge-platform/')
                    and dest.path.startswith('/cdn-cgi/challenge-platform/')):
                self.session.send('Fetch.failRequest', {**params, 'errorReason': 'BlockedByClient'})
                return
        self.session.send('Fetch.continueResponse', params)

    def application_request(self, request, target):
        return self.same_origin(target) and (
            request.is_navigation_request() and self.navigation(target.path)
            or target.path.startswith(('/wday/cxs/', '/wday/calypso/cxs/'))
            or self.auth_post(target))

    def observe_failure(self, request):
        target = urlsplit(request.url)
        if request.failure in TRANSIENT_NETWORK and self.application_request(request, target):
            self.transient_failure = 'a connection timeout or interruption'

    def observe_response(self, response):
        target = urlsplit(response.url)
        if (response.status == 409 and response.request.method == 'POST'
                and self.auth_action == 'register' and self.auth_post(target)):
            self.registration_conflict = True
        if response.status in TRANSIENT_HTTP and self.application_request(response.request, target):
            self.transient_failure = f'HTTP {response.status}'
        if self.same_origin(target) and response.ok and target.path in self.failed_sections:
            if response.request.method in ('POST', 'PUT', 'PATCH'):
                self.saved_sections.add(target.path)
                self.failed_sections.discard(target.path)

    def navigation(self, path):
        base = rf'/(?:[a-z]{{2}}-[A-Z]{{2}}/)?{self.site}'
        # Location slugs vary ("Remote-US-Only" vs "Remote-(US-Only)"); the final requisition segment is stable.
        return re.fullmatch(base + rf'/(?:job/(?:[^/]+/)?{self.req}(?:/apply(?:/applyManually)?)?|login)/?', path)

    def can_register(self):
        return self.trusted_posting or self.origin.hostname in {'127.0.0.1', 'localhost', '::1'}

    def auth_post(self, target):
        return bool(self.auth_action and self.same_origin(target)
                    and (self.auth_action != 'register' or self.can_register())
                    and re.fullmatch(rf'/(?:[a-z]{{2}}-[A-Z]{{2}}/)?{self.site}/{self.auth_action}', target.path))

    def open_verification(self, link):
        if not approved_workday_link(link, self.origin):
            return False
        self.verification_url = link
        self.verifying_link = True
        try:
            response = self.page.goto(link, wait_until='domcontentloaded', timeout=20000)
            return bool(response and response.ok)
        except PlaywrightError:
            return False  # Never propagate a Playwright call log containing the verification URL.
        finally:
            self.verification_url = None
            self.verifying_link = False

    def permitted(self, request, target):
        same_origin = self.same_origin(target)
        path, method = target.path, request.method
        if target.scheme == 'https' and (
                same_origin and path.startswith('/cdn-cgi/challenge-platform/') or
                target.netloc == 'challenges.cloudflare.com' and
                path.startswith(('/cdn-cgi/challenge-platform/', '/turnstile/'))):
            if self.locked and request.is_navigation_request() and request.frame == self.page.main_frame:
                return False
            return method in ('GET', 'HEAD', 'POST', 'OPTIONS')
        if self.locked and (method not in ('GET', 'HEAD', 'OPTIONS') or request.is_navigation_request()):
            return False
        if not same_origin:
            return (method in ('GET', 'HEAD') and not request.is_navigation_request() and target.scheme == 'https'
                    and target.hostname and re.fullmatch(r'(?:wd\d+|www)\.myworkday(?:cdn)?\.com', target.netloc)
                    and path.startswith('/wday/asset/'))
        if method == 'POST' and not self.auth_sent and self.auth_post(target):
            return request.frame == self.page.main_frame
        if request.is_navigation_request():
            return method == 'GET' and self.navigation(path)
        if method in ('GET', 'HEAD', 'OPTIONS'):
            return True
        if method == 'POST' and re.fullmatch(rf'/wday/(?:cxs|calypso/cxs/common)/{self.tenant}/attachments', path):
            return True
        base = rf'/wday/(?:cxs|calypso/cxs/jobapplication)/{self.tenant}'
        if method == 'DELETE' and self.replacing_attachment and self.draft_id:
            return re.fullmatch(base + rf'/jobapplication/{re.escape(self.draft_id)}/(?:resume|resumeattachments|additionalattachments)/[0-9a-f]{{32}}', path)
        if method == 'POST' and re.fullmatch(base + r'/jobpostings/[\w-]+/jobapplications', path):
            if request.post_data != '{}' or self.resuming and (self.draft_id or self.creation_sent):
                return False
            self.creation_sent = True
            return True
        # Questionnaire definitions are read with a POST (no candidate data written).
        if method == 'POST' and re.fullmatch(
                rf'/wday/calypso/cxs/common/{self.tenant}/questionnaire/[0-9a-f]{{32}}/definition', path):
            return True
        # Per-step draft validation on Next (read-only check of the saved draft; never on Review, which is locked).
        if method == 'PUT' and re.fullmatch(base + r'/package/[0-9a-f]{32}/validate', path):
            return True
        return method in ('POST', 'PUT', 'PATCH') and re.fullmatch(
            base + rf'/jobapplication/[\w-]+/(?:{_DRAFT_SECTION})(?:/[0-9a-f]{{32}})?', path)

    def route(self, route):
        req = route.request
        try:
            target = urlsplit(req.url)
            application = self.application_path.fullmatch(target.path) if self.same_origin(target) else None
            if application and application[2] == 'finalize':
                if not (self.allow_finalize and self.locked and self.armed and not self.sent and submit_enabled()
                        and req.method == 'POST' and not target.query and application[1] == self.draft_id
                        and req.frame == self.page.main_frame):
                    self.finalize_blocked += 1
                    route.abort()
                    return
                self.sent = True
                self.dispatched_at = now()
                response = route.fetch(max_redirects=0, timeout=20000)
                try:
                    if response.status == 200:
                        try:
                            payload = response.json()
                        except ValueError:
                            payload = None
                        if isinstance(payload, dict) and isinstance(payload.get('id'), str) and payload['id']:
                            self.receipt = payload['id']
                    self.finalize_answered = True
                    if response.status < 300:
                        route.fulfill(response=response)
                    else:
                        route.abort()
                finally:
                    response.dispose()
                return
            if re.search(r'/(?:finalize|submit(?:application)?|completesubmission)\b', target.path, re.I):
                route.abort()
                return
            if self.verifying_link and req.method not in ('GET', 'HEAD', 'OPTIONS'):
                route.abort()
                return
            if (not self.locked and self.verification_url and req.url == self.verification_url and req.method == 'GET'
                    and req.is_navigation_request() and req.frame == self.page.main_frame):
                self.verification_url = None
                route.continue_(headers={k: v for k, v in req.headers.items() if k != 'referer'})
                return
            if not self.permitted(req, target):
                route.abort()
                return
            if application and re.fullmatch(_DRAFT_SECTION, application[2]):
                if self.draft_id and self.draft_id != application[1]:
                    route.abort()
                    return
                self.draft_id = application[1]
                self.observed_draft = True
            if req.method == 'POST' and self.auth_post(target):
                if self.reserve_registration:
                    self.reserve_registration()
                self.auth_sent = True
            if application and req.method in ('POST', 'PUT', 'PATCH') and re.fullmatch(_DRAFT_SECTION, application[2]):
                self.failed_sections.add(target.path)
            route.continue_()
        except PlaywrightError:
            route.abort()

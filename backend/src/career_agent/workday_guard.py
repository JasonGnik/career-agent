"""Allow Workday draft saves and one explicitly armed finalize for the reviewed draft."""
import re
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import Error as PlaywrightError

from .deck_browser import submit_enabled


GUARD = r"""(() => {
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


class WorkdayGuard:
    def __init__(self, context, page, form, draft_id=None):
        self.page = page
        self.origin = urlsplit(form.apply_url)
        self.site = re.escape(form.board)
        self.job = re.escape(form.job_id)
        self.req = re.escape(form.job_id.rsplit('/', 1)[-1])
        self.tenant = re.escape(urlsplit(form.source_url).hostname.split('.')[0])
        self.locked = False
        self.draft_id = draft_id
        self.observed_draft = False
        self.saved_sections = set()
        self.failed_sections = set()
        self.armed = self.sent = False
        self.receipt = None
        self.finalize_answered = False
        self.replacing_attachment = False
        self.auth_action = None
        self.auth_posts = 0
        context.add_init_script(GUARD)
        context.route('**/*', self.route)
        context.route_web_socket('**/*', lambda socket: socket.close())

    def navigation(self, path):
        base = rf'/(?:[a-z]{{2}}-[A-Z]{{2}}/)?{self.site}'
        # Location slugs vary ("Remote-US-Only" vs "Remote-(US-Only)"); the final requisition segment is stable.
        return re.fullmatch(base + rf'/(?:job/(?:[^/]+/)?{self.req}(?:/apply(?:/applyManually)?)?|login)/?', path)

    def auth_post(self, target):
        return bool(self.auth_action and (target.scheme, target.netloc) == (self.origin.scheme, self.origin.netloc)
                    and re.fullmatch(rf'/(?:[a-z]{{2}}-[A-Z]{{2}}/)?{self.site}/{self.auth_action}', target.path))

    def permitted(self, request, target):
        same_origin = (target.scheme, target.netloc) == (self.origin.scheme, self.origin.netloc)
        path, method = target.path, request.method
        if not same_origin:
            return (method in ('GET', 'HEAD') and not request.is_navigation_request() and target.scheme == 'https'
                    and target.hostname and re.fullmatch(r'(?:wd\d+|www)\.myworkday(?:cdn)?\.com', target.netloc)
                    and path.startswith('/wday/asset/'))
        if request.is_navigation_request():
            return method == 'GET' and self.navigation(path)
        if method in ('GET', 'HEAD', 'OPTIONS'):
            return True
        if method == 'POST' and self.auth_post(target):
            self.auth_posts += 1
            return True
        if method == 'POST' and re.fullmatch(rf'/wday/(?:cxs|calypso/cxs/common)/{self.tenant}/attachments', path):
            return True
        base = rf'/wday/(?:cxs|calypso/cxs/jobapplication)/{self.tenant}'
        if method == 'DELETE' and self.replacing_attachment and self.draft_id:
            return re.fullmatch(base + rf'/jobapplication/{re.escape(self.draft_id)}/(?:resume|resumeattachments|additionalattachments)/[0-9a-f]{{32}}', path)
        if method == 'POST' and re.fullmatch(base + r'/jobpostings/[\w-]+/jobapplications', path):
            return request.post_data == '{}'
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
            same_origin = (target.scheme, target.netloc) == (self.origin.scheme, self.origin.netloc)
            application = re.fullmatch(
                rf'/wday/(?:cxs|calypso/cxs/jobapplication)/{self.tenant}/jobapplication/([\w-]+)/([^/]+)(?:/[0-9a-f]{{32}})?',
                target.path) if same_origin else None
            if application and application[2] == 'finalize':
                if not (self.locked and self.armed and not self.sent and submit_enabled()
                        and req.method == 'POST' and not target.query and application[1] == self.draft_id
                        and req.frame == self.page.main_frame):
                    route.abort()
                    return
                self.sent = True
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
            if self.locked and (req.method not in ('GET', 'HEAD', 'OPTIONS') or req.is_navigation_request()):
                route.abort()
                return
            if application and re.fullmatch(_DRAFT_SECTION, application[2]):
                if self.draft_id and self.draft_id != application[1]:
                    route.abort()
                    return
                self.draft_id = application[1]
                self.observed_draft = True
            if not self.permitted(req, target):
                route.abort()
                return
            if req.method in ('GET', 'HEAD') and not req.is_navigation_request():
                # Allowlisted reads load natively; proxying them through the (serial) handler stalls the page.
                route.continue_()
                return
            if req.method == 'POST' and (re.fullmatch(
                    rf'/wday/(?:cxs|calypso/cxs/common)/{self.tenant}/attachments', target.path) or
                    application and application[2] == 'resume' and
                    req.headers.get('content-type', '').startswith('multipart/form-data;')):
                # Chromium does not expose multipart file bodies to route.fetch (it would send them empty).
                # Pass the allowlisted upload through unchanged instead of replaying it.
                route.continue_()
                return
            # Route interception ends at a server redirect. Never replay a write or follow it outside this guard.
            section_save = application and req.method in ('POST', 'PUT', 'PATCH') and re.fullmatch(_DRAFT_SECTION, application[2])
            if section_save:
                self.failed_sections.add(target.path)
            response = route.fetch(max_redirects=0, timeout=20000)
            if section_save and 200 <= response.status < 300:
                self.saved_sections.add(target.path)
                self.failed_sections.discard(target.path)
            # Static assets (e.g. www.myworkday.com/wday/asset/...) redirect to versioned paths.
            # Follow read-only subresource redirects only while each hop stays allowlisted.
            # Workday auth answers its POST with 303 See Other; that hop is a same-origin GET (cookies kept).
            hops = 0
            auth_post = req.method == 'POST' and self.auth_post(target)
            while 300 <= response.status < 400 and hops < 5:
                dest = urlsplit(urljoin(response.url or req.url, response.headers.get('location', '')))
                if not dest.netloc:
                    break
                if req.method in ('GET', 'HEAD') and not req.is_navigation_request() and self.permitted(req, dest):
                    response.dispose()
                    response = route.fetch(url=dest.geturl(), max_redirects=0, timeout=20000)
                elif (auth_post and response.status in (302, 303) and dest.scheme == 'https'
                      and dest.netloc == self.origin.netloc):
                    response.dispose()
                    response = self.page.context.request.get(dest.geturl(), max_redirects=0, timeout=20000)
                else:
                    break
                hops += 1
            try:
                if 300 <= response.status < 400:
                    dest = urlsplit(urljoin(req.url, response.headers.get('location', '')))
                    if (req.is_navigation_request() and req.method == 'GET' and self.permitted(req, dest)
                            and dest != target):
                        from html import escape
                        url = escape(dest.geturl(), quote=True)
                        route.fulfill(content_type='text/html', body=f'<meta http-equiv="refresh" content="0; url={url}">')
                    else:
                        route.abort()
                else:
                    route.fulfill(response=response)
            finally:
                response.dispose()
        except PlaywrightError:
            route.abort()

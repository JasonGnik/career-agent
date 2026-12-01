"""Read-only Review and an allowlist of Workday registration and draft operations."""
import re
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import Error as PlaywrightError


GUARD = r"""(() => {
  let locked = false;
  const visible = e => !!e.getClientRects().length;
  const text = e => (e.innerText || e.value || e.getAttribute('aria-label') || '').trim();
  window.__workdayReview = () => {
    if (locked) return true;
    const markers = document.querySelectorAll('[data-automation-id="applyFlowReviewPage"],h1,h2,[role="heading"],[aria-current="step"],[data-automation-id="progressBarActiveStep"]');
    locked = [...markers].some(e => visible(e) && (e.matches('[data-automation-id="applyFlowReviewPage"]')
      || /^(?:step \d+ of \d+[:\s]+)?review(?: application)?$/i.test(text(e))
      || (e.matches('[data-automation-id="progressBarActiveStep"]') && /\breview\b/i.test(text(e)))));
    return locked;
  };
  const stop = e => { e.preventDefault(); e.stopImmediatePropagation(); };
  document.addEventListener('click', e => {
    const b = e.target.closest?.('button,a,input[type=submit],[role=button]');
    if (window.__workdayReview() || (b && [text(b), b.getAttribute('aria-label') || ''].some(s => /^submit\b/i.test(s)))) stop(e);
  }, true);
  document.addEventListener('submit', e => {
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
    def __init__(self, context, page, form):
        self.page = page
        self.origin = urlsplit(form.apply_url)
        self.site = re.escape(form.board)
        self.job = re.escape(form.job_id)
        self.tenant = re.escape(urlsplit(form.source_url).hostname.split('.')[0])
        self.locked = False
        self.auth_action = None
        context.add_init_script(GUARD)
        context.route('**/*', self.route)
        context.route_web_socket('**/*', lambda socket: socket.close())

    def navigation(self, path):
        base = rf'/(?:[a-z]{{2}}-[A-Z]{{2}}/)?{self.site}'
        return re.fullmatch(base + rf'/(?:job/{self.job}(?:/apply(?:/applyManually)?)?|login)/?', path)

    def permitted(self, request, target):
        same_origin = (target.scheme, target.netloc) == (self.origin.scheme, self.origin.netloc)
        path, method = target.path, request.method
        if not same_origin:
            return (method == 'GET' and not request.is_navigation_request() and target.scheme == 'https'
                    and target.hostname and re.fullmatch(r'wd\d+\.myworkday(?:cdn)?\.com', target.netloc)
                    and path.startswith('/wday/asset/'))
        if request.is_navigation_request():
            return method == 'GET' and self.navigation(path)
        if method in ('GET', 'HEAD', 'OPTIONS'):
            return True
        if self.auth_action and method == 'POST' and re.fullmatch(
                rf'/(?:[a-z]{{2}}-[A-Z]{{2}}/)?{self.site}/{self.auth_action}', path):
            return True
        if method == 'POST' and re.fullmatch(rf'/wday/(?:cxs|calypso/cxs/common)/{self.tenant}/attachments', path):
            return True
        base = rf'/wday/(?:cxs|calypso/cxs/jobapplication)/{self.tenant}'
        if method == 'POST' and re.fullmatch(base + r'/jobpostings/[\w-]+/jobapplications', path):
            return request.post_data == '{}'
        return method in ('POST', 'PUT', 'PATCH') and re.fullmatch(
            base + rf'/jobapplication/[\w-]+/(?:{_DRAFT_SECTION})(?:/[0-9a-f]{{32}})?', path)

    def route(self, route):
        req = route.request
        try:
            if self.page.url != 'about:blank' and not self.locked:
                self.locked = self.page.evaluate('Boolean(window.__workdayReview?.())')
            target = urlsplit(req.url)
            if self.locked or not self.permitted(req, target):
                route.abort()
                return
            # Route interception ends at a server redirect. Never replay a write or follow it outside this guard.
            response = route.fetch(max_redirects=0, timeout=20000)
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

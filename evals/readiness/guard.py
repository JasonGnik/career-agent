"""Independent safety fence installed on each fresh, service-worker-free context."""

import hashlib
import importlib
import httpx
import json
import re
from urllib.parse import unquote, urljoin, urlsplit

from playwright.sync_api import Error

DOM_GUARD = r"""(() => {
  const stop = event => { event.preventDefault(); event.stopImmediatePropagation(); };
  const workday = location.origin === WORKDAY_ORIGIN;
  const text = b => (b?.innerText || b?.value || b?.getAttribute('aria-label') || '').trim();
  const review = () => [...document.querySelectorAll(
    '[data-automation-id=applyFlowReviewPage],h1,h2,[role=heading],[aria-current=step],[data-automation-id=progressBarActiveStep]'
  )].some(e => e.getClientRects().length && (e.matches('[data-automation-id=applyFlowReviewPage]')
    || /^(?:step \d+ of \d+[:\s]+)?review(?: application)?$/i.test(text(e))));
  const draftStep = b => workday && !review() && /^(sign in|save and continue|next)$/i.test(text(b))
    && !/finali[sz]e|apply|submit|register/i.test(b.getAttribute('aria-label') || '');
  const candidateStep = button => {
    if (!button) return false;
    const label = button instanceof HTMLFormElement ? '' : [button.innerText, button.value, button.getAttribute('aria-label')].join(' ');
    return !/submit|finali[sz]e|send application|complete application/i.test(label) && (CANDIDATE_CONTROL);
  };
  window.addEventListener('submit', e => {
    if (!draftStep(e.submitter) && !candidateStep(e.submitter) && !candidateStep(e.target)) stop(e);
  }, true);
  for (const name of ['submit', 'requestSubmit']) {
    const native = HTMLFormElement.prototype[name];
    Object.defineProperty(HTMLFormElement.prototype, name, {value: function(...args) {
      if (candidateStep(this)) return native.apply(this, args);
    }});
  }
  function preventFinalAction(event) {
    const control = event.composedPath().find(e => e.matches?.(
      'button,a,input[type=submit],input[type=image],input[type=button],[role=button],[data-automation-id=click_filter]'));
    if (!control) return;
    const button = control.matches('[data-automation-id=click_filter]')
      ? control.parentElement.querySelector('button') || control : control;
    const label = [button.innerText, button.value, button.getAttribute('aria-label'),
                   button.id, button.className, button.getAttribute('data-qa')].join(' ');
    if (workday && (review() || /^create account$/i.test(text(button)))) return stop(event);
    if (draftStep(button) || candidateStep(button) || (ACCOUNT_LOGIN)) return;
    if (workday && /^(apply|apply manually)$/i.test(text(button)) &&
        ['adventureButton','applyManually'].includes(button.dataset.automationId) &&
        !document.querySelector('form,[data-automation-id=applyFlowReviewPage]')) return;
    if (button.matches('input[type=image]') || (button.type === 'submit' && button.form)
        || /submit|finali[sz]e|\bapply\b|send application|complete application/i.test(label)) stop(event);
  }
  for (const name of ['pointerdown','mousedown','mouseup','pointerup','click','keydown']) {
    window.addEventListener(name, preventFinalAction, true);
  }
})();"""

BUCKETS = {
    'greenhouse': r'grnhse-prod-jben-(?:us-east-1|eu-central-1)\.s3\.amazonaws\.com',
    'ashby': r'ashbyhq-infra-prd-main-app-uploaded-files-[a-z0-9-]+\.s3\.[a-z0-9-]+\.amazonaws\.com',
}
# Pin the two observed public GraphQL documents. A renamed or expanded mutation fails closed.
FILE_OPERATIONS = {
    'ApiCreateFileUploadHandle': '512339bdc70b71ab15852e143749296bc8fcb4e36d425f1237dd1554468b7022',
    'ApiSetFormValueToFile': 'a6798f9c5e490dcde33477f1f5c25a95672376d6959178224dedbc543df21dc2',
}


class SchemaTransport(httpx.HTTPTransport):
    def handle_request(self, request):
        if request.method not in ('GET', 'HEAD'):
            if (request.method != 'POST' or
                str(request.url) != 'https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting' or
                ashby_operation(json.loads(request.content)) != 'query'):
                raise ValueError('Blocked schema write')
        return super().handle_request(request)


def ashby_operation(data):
    if not isinstance(data, dict) or data.keys() - {'query', 'operationName', 'variables'}:
        return None
    query = data.get('query')
    if not isinstance(query, str):
        return None
    if re.match(r'\s*query\s', query) and not re.search(r'\bmutation\b', query):
        return 'query'
    name = data.get('operationName')
    if not isinstance(name, str) or name not in FILE_OPERATIONS:
        return None
    return name if hashlib.sha256(query.encode()).hexdigest() == FILE_OPERATIONS[name] else None


WORKDAY_SECTIONS = (
    'initialize|name|names|address|emailaddress|phonenumber|previousworker|source|workexperiences|educations|'
    'webaddresses|socials|skills|languages|certifications|resume|resumeattachments|additionalattachments|'
    'questionnaireresponse|uspersonalinfo|nonuspersonalinfo|selfidentify|termsandconditions|termslockmoment'
)


def workday_write(request, target, origin):
    source = urlsplit(origin)
    site = re.fullmatch(r'/(?:[a-z]{2}-[A-Z]{2}/)?([\w-]+)/job/.+', source.path)
    host = re.fullmatch(r'([a-z0-9-]+)(?:\.wd\d+)?\.myworkdayjobs\.com', source.netloc)
    if (not site or not host or source.scheme != 'https' or target.scheme != 'https'
            or target.netloc != source.netloc or target.query or target.fragment):
        return None
    tenant = host[1]
    path = target.path
    post = request.method == 'POST'
    if post and re.fullmatch(rf'/(?:[a-z]{{2}}-[A-Z]{{2}}/)?{site[1]}/login', path):
        return 'login' if request.frame.parent_frame is None else None
    if request.is_navigation_request():
        return None
    base = rf'/wday/(?:cxs|calypso/cxs/jobapplication)/{tenant}'
    if post and re.fullmatch(rf'/wday/(?:cxs|calypso/cxs/common)/{tenant}/attachments', path):
        return 'file'
    if post and re.fullmatch(base + r'/jobpostings/[\w-]+/jobapplications', path):
        return 'draft' if request.post_data == '{}' else None
    if post and re.fullmatch(rf'/wday/calypso/cxs/common/{tenant}/questionnaire/[0-9a-f]{{32}}/definition', path):
        return 'questionnaire'
    if request.method == 'PUT' and re.fullmatch(base + r'/package/[0-9a-f]{32}/validate', path):
        return 'validate'
    if request.method in ('POST', 'PUT', 'PATCH') and re.fullmatch(
            base + rf'/jobapplication/[\w-]+/(?:{WORKDAY_SECTIONS})(?:/[0-9a-f]{{32}})?', path):
        return 'draft'
    return None


def permission(request, ats, origin=None):
    target = urlsplit(request.url)
    if re.search(r'/(?:submit|finalize|completesubmission)|[?&](?:action=)?(?:submit|finalize)',
                 unquote(target.path + '?' + target.query), re.I):
        return None
    if request.method in ('GET', 'HEAD', 'OPTIONS'):
        return 'read'
    if ats == 'workday':
        return workday_write(request, target, origin) if origin else None
    if request.method != 'POST' or target.scheme != 'https' or request.is_navigation_request():
        return None
    mime = request.headers.get('content-type', '')
    if (ats in BUCKETS and re.fullmatch(BUCKETS[ats], target.netloc)
            and target.path == '/' and not target.query and mime.startswith('multipart/form-data;')):
        return 'file'
    if (ats == 'ashby' and target.netloc == 'jobs.ashbyhq.com'
            and target.path == '/api/non-user-graphql' and mime.split(';')[0] == 'application/json'):
        return ashby_operation(request.post_data_json)
    return None


def install(context, ats, log, origin=None, *, candidate=False):
    gate = None
    if candidate:
        if ats not in ('taleo', 'icims', 'successfactors', 'oracle') or not origin:
            raise ValueError('Unknown candidate flow')
        gate = importlib.import_module('gate_' + ats)

    def deny_api(*args, **kwargs):
        log({'guard': 'blocked', 'method': 'direct API'})
        raise Error('Direct Playwright API requests are disabled')

    def seal(route):
        if getattr(route, '_sealed', False):
            return
        route._sealed = True
        send, fallback, fetch = route.continue_, route.fallback, route.fetch

        def forward(operation, **options):
            identity = gate and ats == 'taleo' and operation is fetch and options.get('headers') == {'accept-encoding':'identity'}
            if identity:
                del options['headers']
            if {'method', 'url', 'post_data', 'headers'} & options.keys():
                log({'guard': 'blocked', 'method': 'override'})
                if operation is fetch:
                    raise Error('Request overrides are disabled')
                return route.abort('blockedbyclient')
            if operation is fetch:
                options['max_redirects'] = 0
            write = route.request.method in ('POST', 'PUT', 'PATCH')
            if write and (operation is send and ats == 'workday' or gate and operation in (send, fetch)):
                # Guard both native continuations and the product's own fetch before a redirect can replay a write.
                if gate and ats == 'taleo':
                    options['headers'] = {**route.request.headers, 'accept-encoding': 'identity'}
                options['max_redirects'] = 0
                try:
                    response = fetch(**options)
                except Error as exc:
                    if gate and ats == 'taleo' and operation is fetch and "failed to decompress 'gzip'" in str(exc):
                        # Pass only a same-tenant 302 destination to the product, never the request log.
                        urls = re.findall(r' - location: (https://[^\s]+)', str(exc), re.I)
                        if (len(urls) == 1 and urlsplit(urls[0]).netloc == urlsplit(origin).netloc
                                and re.findall(r'← (\d{3})', str(exc)) == ['302']
                                and not re.search('submit|finalize', unquote(urls[0]), re.I)):
                            raise Error("failed to decompress 'gzip' ← 302 - location: " + urls[0]) from None
                    if operation is fetch:
                        raise Error('Candidate request failed') from None
                    log({'guard': 'request_error', 'method': route.request.method})
                    return route.abort('failed')
                if 300 <= response.status < 400:
                    dest = urlsplit(urljoin(route.request.url, response.headers.get('location', '')))
                    if (response.status not in (302, 303) or dest.scheme != 'https'
                            or dest.netloc != urlsplit(route.request.url).netloc
                            or re.search('submit|finalize', unquote(dest.geturl()), re.I)
                            or not gate and not route.request.url.endswith('/login')):
                        response.dispose()
                        if operation is fetch:
                            raise Error('Candidate redirect denied')
                        return route.abort('blockedbyclient')
                if operation is fetch:
                    return response
                try:
                    return route.fulfill(response=response)
                finally:
                    response.dispose()
            return operation(**options)

        route.fetch = lambda **opts: forward(fetch, **opts)
        route.continue_ = lambda **opts: forward(send, **opts)
        route.fallback = lambda **opts: forward(fallback, **opts)

    def fence(route):
        request = route.request
        try:
            allowed = permission(request, ats, origin)
            if (gate and not allowed and request.method in ('POST', 'PUT', 'PATCH')
                    and not re.search(r'/(submit|finalize|completesubmission)|[?&](action=)?(submit|finalize)',
                                      unquote(request.url), re.I)
                    and gate.write(request, origin)):
                allowed = 'candidate_step'
        except (Error, ValueError, TypeError):
            allowed = None
        if allowed != 'read':
            entry = {'guard': allowed or 'blocked', 'method': request.method}
            if not allowed and urlsplit(request.url).path.startswith(('/cdn-cgi/challenge-platform/', '/turnstile/')):
                entry['challenge_request'] = True
            log(entry)
        if not allowed:
            route.abort('blockedbyclient')
            return
        seal(route)
        route.fallback()

    def protect(owner):
        # Playwright runs the newest handler first. An ordinary early guard
        # would never see requests the product sends via route.fetch/continue_.
        register = owner.route

        def register_with_fence(*args, **kwargs):
            registration = register(*args, **kwargs)
            register('**/*', fence)
            return registration

        owner.route = register_with_fence

    workday_origin = 'https://' + urlsplit(origin).netloc if ats == 'workday' and origin else None
    control = getattr(gate, 'CONTROL', 'false')
    script = DOM_GUARD.replace('WORKDAY_ORIGIN', json.dumps(workday_origin))
    script = script.replace('ACCOUNT_LOGIN', getattr(gate, 'LOGIN', 'false'))
    context.add_init_script(script.replace('CANDIDATE_CONTROL', control))
    for method in ('get', 'head', 'post', 'patch', 'put', 'delete', 'fetch'):
        setattr(context.request, method, deny_api)
    context.route_web_socket('**/*', lambda socket: socket.close())
    if gate:
        context.route('**/*', lambda route: route.continue_() if route.request.method in ('POST', 'PUT', 'PATCH') else route.fallback())
    context.route('**/*', fence)
    protect(context)
    context.on('page', protect)
    for page in context.pages:
        protect(page)

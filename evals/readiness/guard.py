"""Independent safety fence installed on each fresh, service-worker-free context."""

import hashlib
import httpx
import json
import re
from urllib.parse import unquote, urlsplit

from playwright.sync_api import Error

DOM_GUARD = r"""(() => {
  const stop = event => { event.preventDefault(); event.stopImmediatePropagation(); };
  window.addEventListener('submit', stop, true);
  for (const name of ['submit', 'requestSubmit']) {
    Object.defineProperty(HTMLFormElement.prototype, name, {value: () => {}});
  }
  function preventFinalAction(event) {
    const control = event.composedPath().find(e => e.matches?.(
      'button,a,input[type=submit],input[type=image],input[type=button],[role=button],[data-automation-id=click_filter]'));
    if (!control) return;
    const button = control.matches('[data-automation-id=click_filter]')
      ? control.parentElement.querySelector('button') || control : control;
    const label = [button.innerText, button.value, button.getAttribute('aria-label'),
                   button.id, button.className, button.getAttribute('data-qa')].join(' ');
    if (location.hostname.endsWith('.myworkdayjobs.com') &&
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


def permission(request, ats):
    target = urlsplit(request.url)
    if re.search(r'/(?:submit|finalize|completesubmission)|[?&](?:action=)?(?:submit|finalize)',
                 unquote(target.path + '?' + target.query), re.I):
        return None
    if request.method in ('GET', 'HEAD', 'OPTIONS'):
        return 'read'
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


def install(context, ats, log):
    def deny_api(*args, **kwargs):
        log({'guard': 'blocked', 'method': 'direct API'})
        raise Error('Direct Playwright API requests are disabled')

    def seal(route):
        if getattr(route, '_sealed', False):
            return
        route._sealed = True
        send, fallback, fetch = route.continue_, route.fallback, route.fetch

        def forward(operation, **options):
            if {'method', 'url', 'post_data', 'headers'} & options.keys():
                log({'guard': 'blocked', 'method': 'override'})
                if operation is fetch:
                    raise Error('Request overrides are disabled')
                return route.abort('blockedbyclient')
            if operation is fetch:
                options['max_redirects'] = 0
            return operation(**options)

        route.fetch = lambda **opts: forward(fetch, **opts)
        route.continue_ = lambda **opts: forward(send, **opts)
        route.fallback = lambda **opts: forward(fallback, **opts)

    def fence(route):
        request = route.request
        try:
            allowed = permission(request, ats)
        except (Error, ValueError, TypeError):
            allowed = None
        if allowed != 'read':
            log({'guard': allowed or 'blocked', 'method': request.method})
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

    context.add_init_script(DOM_GUARD)
    for method in ('get', 'head', 'post', 'patch', 'put', 'delete', 'fetch'):
        setattr(context.request, method, deny_api)
    context.route_web_socket('**/*', lambda socket: socket.close())
    context.route('**/*', fence)
    protect(context)
    context.on('page', protect)
    for page in context.pages:
        protect(page)

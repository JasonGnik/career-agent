"""Public Taleo career sections. Gate each JSF write by its command."""
from email.parser import BytesParser
import hashlib
import re
from urllib.parse import parse_qs, urlsplit

from .ats_schema import FormField


HOST = 'cookcountyil.taleo.net'
PUBLIC = '/careersection/200/'
STARBUCKS = 'tas-starbucks.taleo.net'
MASS = 'massanf.taleo.net'
SECTIONS = {HOST: PUBLIC, STARBUCKS: '/careersection/1000222ef/', MASS: '/careersection/ex/'}
STATEMENT = '/careersection/careersection/privacyagreement/statementBeforeAuthentification.jsf'
ACCESS = '/careersection/iam/accessmanagement/'
FLOW = '/careersection/careersection/candidateacquisition/flow.jsf'
DIALOG = 'dialogTemplate-dialogForm-'
AGREE = DIALOG + 'StatementBeforeAuthentificationContent-ContinueButton'
ACCEPT = 'et-ef-content-flowTemplate-LegalDisclaimerPage-legalDisclaimerContinueButton'
RESUME = 'editTemplateMultipart-editForm-content-ftf-saveContinueCmd'
CONTINUE = 'et-ef-content-ftf-saveContinueCmd'


def requisition(posting):
    link = urlsplit(posting.apply_url)
    if (posting.ats != 'taleo' or link.scheme != 'https' or link.netloc != posting.host or link.fragment
            or (link.netloc, link.path) not in {
                (HOST, PUBLIC + 'jobdetail.ftl'), (HOST, '/careersection/250/jobdetail.ftl'),
                (STARBUCKS, SECTIONS[STARBUCKS] + 'jobdetail.ftl'), (MASS, SECTIONS[MASS] + 'jobdetail.ftl')}):
        return None
    pattern = r'job=([0-9A-Z]{8})' if posting.host == MASS else r'job=([0-9]+)'
    match = re.fullmatch(pattern, link.query)
    return match[1] if match else None


def same_job(url, posting):
    link = urlsplit(url)
    params = parse_qs(link.query, keep_blank_values=True)
    return (link.scheme == 'https' and link.netloc == posting.host and not link.fragment
            and link.path == SECTIONS[posting.host] + 'jobapply.ftl'
            and params.get('job') == [requisition(posting)] and set(params) <= {'job', 'lang'}
            and params.get('lang', ['en']) == ['en'])


def redirect(error, request, posting):
    # Some Taleo servers mark a bodyless 302 as gzip. Chromium has the cookies,
    # but Playwright raises while decompressing. Only recover a validated GET.
    text = str(error)
    if ("failed to decompress 'gzip'" not in text or re.findall(r'← (\d{3})', text) != ['302']
            or request.method != 'POST' or urlsplit(request.url).netloc != posting.host):
        return None
    links = re.findall(r' - location: (https://[^\s]+)', text, re.I)
    if len(links) != 1:
        return None
    link = urlsplit(links[0])
    if link.netloc != posting.host or link.fragment:
        return None
    if same_job(links[0], posting):
        return links[0]
    params = parse_qs(link.query, keep_blank_values=True)
    for action in ('Login', 'Register'):
        if (urlsplit(request.url).path == ACCESS + 'iamSecured' + action + '.jss'
                and link.path == ACCESS + action.lower() + '.jsf'
                and set(params) == {'secured' + action, 'redirectionURI'}
                and params['secured' + action] == ['true'] and len(params['redirectionURI']) == 1
                and same_job(params['redirectionURI'][0], posting)):
            return links[0]
    return None


def resume_command(mime, body):
    message = BytesParser().parsebytes(b'Content-Type: ' + mime.encode() + b'\r\n\r\n' + body)
    data = {}
    file = False
    if not message.is_multipart():
        return False
    for part in message.get_payload():
        name = part.get_param('name', header='content-disposition')
        if not name or name in data or part.is_multipart():
            return False
        data[name] = part.get_payload(decode=True)
        if part.get_filename():
            if (file or not name.endswith('-UploadResumeBlock-ResumeUploadInputFile')
                    or not data[name].startswith(b'%PDF-')):
                return False
            file = True
    return (any(name.endswith('-UploadResumeBlock-resumeUploadRadio') for name in data)
            and all(data.get(k) == b'' for k in ('vmAction', 'action', 'jsfCmdParams'))
            and data.get('jsfCmdId') == (RESUME.encode() if file else b''))


def allowed_write(request, posting, email):
    source, target = urlsplit(request.frame.url), urlsplit(request.url)
    if (not requisition(posting) or request.method != 'POST' or not request.is_navigation_request()
            or request.frame.parent_frame is not None or target.fragment
            or not source.netloc == target.netloc == posting.host
            or not source.scheme == target.scheme == 'https'):
        return False
    if posting.host == MASS:
        from .taleo_mass import allowed_write
        return allowed_write(request, posting, email)
    mime = request.headers.get('content-type', '')
    wizard = (posting.host == HOST and target.path == FLOW and not target.query and source.path in (PUBLIC + 'jobapply.ftl', FLOW))
    if mime.startswith('multipart/form-data;'):
        return wizard and resume_command(mime, request.post_data_buffer or b'')
    if mime.split(';')[0] != 'application/x-www-form-urlencoded':
        return False
    values = parse_qs(request.post_data or '', keep_blank_values=True)
    cmd = values.get('jsfCmdId')
    if not cmd or len(cmd) != 1 or any('submit' in key.lower() or 'sendMeJobs' in key for key in values):
        return False
    if target.path == STATEMENT:
        return (posting.host == STARBUCKS and same_job(request.frame.url, posting) and not target.query
                and cmd == [AGREE])
    if wizard:
        if cmd == [ACCEPT]:
            return source.path == PUBLIC + 'jobapply.ftl'
        if cmd != [CONTINUE] or any(values.get(k) != [''] for k in ('vmAction', 'action', 'jsfCmdParams', 'akAlertCmd')):
            return False
        return (any(k.endswith('_personal_info_EmailAddress') and v == [email] for k, v in values.items())
                or any(k.endswith('_basicprofile_UDFBasicProfile_PreviousCookCountyEmployee') for k in values)
                or any('-preq-' in key and key.endswith(':questionNo')
                       and key.removesuffix(':questionNo') + '-qr' in values for key in values))
    if source.path not in (ACCESS + 'login.jsf', ACCESS + 'register.jsf'):
        return False
    actions = {
        'login.jsf': ('login-defaultCmd', 'login-register'),
        'iamSecuredLogin.jss': ('login-defaultCmd',),
        'register.jsf': ('defaultCmd',),
        'iamSecuredRegister.jss': ('defaultCmd',),
    }
    return any(target.path == ACCESS + action and cmd[0] in {DIALOG + key for key in keys}
               for action, keys in actions.items())


def check(flow):
    url = urlsplit(flow.page.url)
    if url.scheme != 'https' or url.netloc != flow.posting.host:
        flow.stop('Taleo changed the employer during sign-in.')
    flow.challenge()
    return url.path


def click(flow, control, label):
    check(flow)
    if control.count() != 1 or control.input_value() != label or not control.is_enabled():
        flow.stop('Taleo changed the current step. Check the employer page.')
    control.click(timeout=15000)
    flow.page.wait_for_load_state('domcontentloaded', timeout=15000)


def sign_in(flow, job):
    page = flow.page
    host = flow.posting.host
    section = SECTIONS[host]
    url = f'https://{host}{section}jobapply.ftl?job={job}'
    page.goto(url, wait_until='domcontentloaded', timeout=25000)
    if host == STARBUCKS and page.title() == 'Privacy Statement':
        if (not same_job(page.url, flow.posting) or not flow.cfg.confirm_policy_reading
                or flow.profile.get('answer_preferences', {}).get('agree_acknowledgements') is False):
            flow.stop('Review the employer’s privacy statement.')
        click(flow, page.locator('#' + AGREE), 'I Accept')
    return_to = parse_qs(urlsplit(page.url).query).get('redirectionURI', [])
    if (check(flow) != ACCESS + 'login.jsf' or page.title() != 'Login'
            or 'employees only' in page.locator('body').inner_text().lower()
            or len(return_to) != 1 or not same_job(return_to[0], flow.posting)):
        flow.stop('Taleo did not open the public sign-in for this job.')
    email = flow.profile['email']
    if flow.account.host != host or flow.account.email != email:
        flow.stop('Check the email and employer on this card.')
    dialog = '#' + DIALOG
    creating = flow.account.status() is None
    if creating:
        click(flow, page.locator(dialog + 'login-register'),
              'New Candidate' if host == STARBUCKS else 'New Users Register HERE')
        title = 'New Candidate Registration' if host == STARBUCKS else 'New User Registration'
        if check(flow) not in (ACCESS + 'login.jsf', ACCESS + 'register.jsf') or page.title() != title:
            flow.stop('Taleo did not show the expected registration form.')
        for key in ('userName', 'email', 'emailConfirm'):
            page.locator(dialog + key).fill(email)
        controls = [page.locator(dialog + key) for key in ('password', 'passwordConfirm')]
        flow.account.fill_password(controls, creating=True)
        flow.account.mark('registration_pending')
        click(flow, page.locator(dialog + 'defaultCmd'), 'Register')
    else:
        page.locator(dialog + 'login-name1').fill(email)
        flow.account.fill_password([page.locator(dialog + 'login-password')], creating=False)
        login = page.locator(dialog + 'login-defaultCmd')
        if 'iamSecuredLogin.jss' not in (login.get_attribute('onclick') or ''):
            flow.stop('Check the employer sign-in page.')
        click(flow, login, 'Submit' if host == STARBUCKS else 'Login')
    page.wait_for_url(lambda u: same_job(u, flow.posting) or urlsplit(u).path == section + 'unsupported.ftl',
                      wait_until='domcontentloaded', timeout=16000)
    if check(flow) == section + 'unsupported.ftl':
        flow.stop('Taleo says this application address is unsupported. Check the public employer posting.')
    if not same_job(page.url, flow.posting):
        flow.stop('Check the candidate account on the Taleo sign-in page.')
    flow.account.mark('signed_in')
    if page.title() == 'Privacy Agreement':
        if (not flow.cfg.confirm_policy_reading
                or flow.profile.get('answer_preferences', {}).get('agree_acknowledgements') is False):
            flow.stop('Review the employer’s privacy agreement before continuing.')
        click(flow, page.locator('#' + ACCEPT), 'I Accept')
        if (check(flow) == FLOW and page.title() == 'Error - Candidate Personal Information'
                and 'You must answer all mandatory questions.' in page.locator('body').inner_text()):
            page.goto(url, wait_until='domcontentloaded', timeout=20000)


def parse_resume(flow, title='Resume Parsing'):
    page = flow.page
    if page.title() != title:
        return
    check(flow)
    field = FormField(id='resume', name='resume', label='Resume', type='file', file_upload=True,
                      required=True, raw_type='file')
    draft = flow.draft([field], title)
    if draft.answers[field.id].value != 'resume' or 'resume' not in flow.files:
        flow.stop('Choose your résumé before continuing.')
    control = page.locator('input[id$=ResumeUploadInputFile]')
    if not control.is_enabled():
        page.locator('input[id$=resumeUploadRadio_2]').check()
        page.wait_for_function("() => document.querySelector('input[id$=ResumeUploadInputFile]')?.disabled === false")
    check(flow)
    payload = flow.files['resume'].read_bytes()
    digest = flow.hashes['resume']
    if not payload.startswith(b'%PDF-') or hashlib.sha256(payload).hexdigest() != digest:
        flow.stop('The résumé changed after review.')
    # File paths disappear from Chromium's intercepted multipart body. Keep the approved bytes in memory.
    control.set_input_files(dict(name='resume.pdf', mimeType='application/pdf', buffer=payload))
    actual = control.evaluate("""async el => Array.from(new Uint8Array(await crypto.subtle.digest(
        'SHA-256', await el.files[0].arrayBuffer())), n => n.toString(16).padStart(2, '0')).join('')""")
    flow.report([field], draft, [dict(id=field.id, label=field.label, value=['resume.pdf'], sha256=actual,
                                     status='filled' if actual == digest else 'unverified')])
    click(flow, page.locator('#' + RESUME), 'Save and Continue')
    page.wait_for_function('previous => document.title !== previous', arg=title, timeout=20000)


def run(flow):
    page = flow.page
    job = requisition(flow.posting)
    if not job or page.url != flow.posting.apply_url:
        flow.stop('Taleo redirected away from the selected posting.')
    if 'server encountered an internal error' in page.locator('body').inner_text().lower():
        flow.stop('Taleo returned a server error before opening the job.')
    page.wait_for_function("() => document.title.length > 0")
    title = page.title()
    if not title.endswith('(' + job + ')'):
        flow.stop('Taleo did not show the expected requisition.')
    public = f'https://{flow.posting.host}{SECTIONS[flow.posting.host]}jobdetail.ftl?job={job}'
    if page.url != public:
        page.goto(public, wait_until='domcontentloaded', timeout=25000)
    check(flow)
    page.wait_for_function("() => document.title.length > 0 || /job is no longer available/i.test(document.body.innerText)")
    if 'job is no longer available' in page.locator('body').inner_text().lower():
        flow.stop('The public Taleo job is no longer available.')
    if page.url != public or page.title() != title:
        flow.stop('The external Taleo posting does not match this job.')
    if flow.posting.host == MASS:
        from .taleo_mass import run as mass_apply
        return mass_apply(flow)
    sign_in(flow, job)
    check(flow)
    if flow.posting.host == STARBUCKS:
        flow.stop('Check the next step of your Starbucks candidate profile.')
    parse_resume(flow)
    check(flow)
    from .generic_fields import extract_fields
    if extract_fields(flow.page):
        return flow.handoff_walk()
    from .taleo_steps import run_steps
    return run_steps(flow)

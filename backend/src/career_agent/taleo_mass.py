"""MassCareers account setup and application. Keep employer credentials in the candidate vault."""
from datetime import datetime
from email.parser import BytesParser
from email.utils import parseaddr
import re
import secrets
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import TimeoutError

from .ats_drafting import Answer
from .ats_schema import FormField
from .gate_taleo import (
    ACCESS, AGREE, DIALOG, FLOW, MASS, RESUME, STATEMENT, check, click, parse_resume, requisition, resume_command, same_job,
)
from .verification_inbox import headers, mail_parts


RECOVERY = '/careersection/careersection/accessmanagement/'
QUESTIONS = RECOVERY + 'changeQuestionsAnswers.jsf'
CONFIRM_QUESTIONS = ACCESS + 'changeQuestionsAnswers.jsf'
PASSWORD = ACCESS + 'changePassword.jsf'
LOGIN = ACCESS + 'login.jsf'
REGISTER = ACCESS + 'register.jsf'
CONFIRM = ACCESS + 'registerAccessCodeConfirm.jsf'
DEFAULT = DIALOG + 'defaultCmd'
HOST = 'https://' + MASS
SENDER = 'masscareers@invalidemail.com'
SUBJECT = 'Commonwealth, MA: Registration Confirmation'


def recovery(flow):
    page, account = flow.page, flow.account
    if (check(flow) != QUESTIONS or page.title() != 'Security Question' or account.host != MASS
            or page.locator('input[type=password]:visible').count() != 4
            or page.locator('input[type=text]:visible').count() != 2
            or page.locator('input[type=checkbox],input[type=radio]').count()):
        flow.stop('Check the required recovery questions on MassCareers.')
    controls = []
    for i in (0, 1):
        fields = [page.locator(f'form#dialogTemplate-dialogForm input[type={kind}][id$="-{i}-{key}"]:visible')
                  for key, kind in (('question', 'text'), ('hiddenAnswer', 'password'), ('answerConfirm', 'password'))]
        if not all(field.count() == 1 and not field.input_value() and field.is_editable() for field in fields):
            flow.stop('Check the existing recovery questions on MassCareers.')
        controls.append(fields)
    with account._locked() as accounts:
        record = accounts[MASS]
        if 'recovery_keys' not in record:
            record['recovery_keys'] = [secrets.token_hex(16), secrets.token_hex(16)]
            account._save(accounts)
        keys = record['recovery_keys']
    try:
        for i, (question, answer, repeat) in enumerate(controls):
            question.fill('What is my ' + ('first', 'second')[i] + ' recovery key?')
            answer.fill(keys[i])
            repeat.fill(keys[i])
    except Exception:
        flow.stop('MassCareers could not accept the recovery keys.')
    click(flow, page.locator('#' + DEFAULT), 'OK')


def _attachment_command(mime, raw):
    message = BytesParser().parsebytes(b'Content-Type: ' + mime.encode() + b'\r\n\r\n' + raw)
    if not message.is_multipart():
        return False
    fields = {}
    for part in message.get_payload():
        name = part.get_param('name', header='content-disposition')
        if (not name or name in fields or part.is_multipart() or part.get_filename()
                or 'submit' in name.lower() or 'esignature' in name.lower()):
            return False
        fields[name] = part.get_payload(decode=True)
    selected = [k.removesuffix(':selectionid') for k in fields if k.endswith(':selectionid')]
    return (len(selected) == 1 and 'AttachedFilesBlock-' in selected[0]
            and fields.get('jsfCmdId') == RESUME.encode()
            and all(fields.get(k) == b'' for k in ('vmAction', 'action', 'jsfCmdParams', 'akAlertCmd'))
            and any(k.endswith('AttachedFilesBlock-uploadedFile') and not v for k, v in fields.items())
            and fields[selected[0] + ':selectionid'] == fields.get(selected[0] + ':resumeselectionid') == b'on')


def allowed_write(request, posting, email):
    source, target = urlsplit(request.frame.url), urlsplit(request.url)
    if (request.method != 'POST' or not request.is_navigation_request() or request.frame.parent_frame is not None
            or source.netloc != MASS or target.netloc != MASS or source.scheme != 'https' or target.scheme != 'https'
            or posting.host != MASS or not requisition(posting) or not email or target.query or target.fragment):
        return False
    mime = request.headers.get('content-type', '')
    if mime.startswith('multipart/form-data;'):
        return (target.path == FLOW and (source.path == FLOW or same_job(request.frame.url, posting))
                and (resume_command(mime, request.post_data_buffer or b'')
                     or _attachment_command(mime, request.post_data_buffer or b'')))
    if mime.split(';')[0] != 'application/x-www-form-urlencoded':
        return False
    values = parse_qs(request.post_data or '', keep_blank_values=True)
    if (any(re.search(r'submit|sendmejobs|esignature|finaliz', key, re.I) for key in values)
            or any(values.get(key, ['']) != [''] for key in ('vmAction', 'action', 'jsfCmdParams'))):
        return False
    command = values.get('jsfCmdId')
    if target.path == FLOW:
        if (not (source.path == FLOW or same_job(request.frame.url, posting))
                or command != ['et-ef-content-ftf-saveContinueCmd']
                or any(values.get(k) != [''] for k in ('vmAction', 'action', 'jsfCmdParams', 'akAlertCmd'))):
            return False
        personal = (any(k.endswith('_personal_info_EmailAddress') and v == [email] for k, v in values.items())
                    and any(k.endswith('_CWMA_STATE') for k in values))
        questions = any(('-preq-' in k or '-koq-' in k) and k.endswith(':questionNo')
                        and k.removesuffix(':questionNo') + '-qr' in values for k in values)
        education = all(any(k.endswith('_education_' + field) for k in values)
                        for field in ('Institution', 'Program', 'StudyLevel'))
        work = all(any(k.endswith('_experience_' + field) for k in values)
                   for field in ('Employer', 'JobFunction', 'BeginDate.month', 'BeginDate.year'))
        names = ('_certification_Certification', '_certification_numberId', '_certification_organization')
        optional = all(any(k.endswith(name) and v == [''] for k, v in values.items()) for name in names)
        return (personal or questions or education or work or optional) and not any('PermissionToContact' in k for k in values)
    if target.path == STATEMENT:
        return same_job(request.frame.url, posting) and command == [AGREE]
    if source.path == LOGIN and target.path == LOGIN and command == [DIALOG + 'login-register']:
        return True
    if source.path == LOGIN and target.path in (ACCESS + 'iamSecuredLogin.jss', LOGIN):
        if command != [DIALOG + 'login-defaultCmd']:
            return False
        if target.path != LOGIN:
            return values.get(DIALOG + 'login-name1') == [email]
        # The secured sign-in redirects to an empty relay form. No credentials
        # may be sent again, and the redirect must be for the selected job.
        query = parse_qs(source.query, keep_blank_values=True)
        return (query.get('securedLogin') == ['true'] and len(query.get('redirectionURI', [])) == 1
                and same_job(query['redirectionURI'][0], posting)
                and all(values.get(DIALOG + name) == [''] for name in ('login-name1', 'login-password')))
    if command != [DEFAULT]:
        return False
    if source.path in (LOGIN, REGISTER) and target.path in (ACCESS + 'iamSecuredRegister.jss', REGISTER):
        return all(values.get(DIALOG + name) == [email] for name in ('userName', 'email', 'emailConfirm'))
    if source.path == REGISTER and target.path == CONFIRM:
        return True
    if source.path == PASSWORD and target.path in (ACCESS + 'iamSecuredChangePassword.jss', PASSWORD):
        return all(DIALOG + name in values for name in ('oldPassword', 'newPassword1', 'confirmPassword1'))
    if source.path in (QUESTIONS, CONFIRM_QUESTIONS) and target.path in (RECOVERY + 'iamSecuredChangeQuestionAnswer.jss', CONFIRM_QUESTIONS):
        return all(sum(k.startswith(DIALOG) and k.endswith(f'-{i}-{name}') for k in values) == 1
                   for i in (0, 1) for name in ('question', 'hiddenAnswer', 'answerConfirm'))
    return False


def temporary_password(payload, email):
    sender, subject = headers(payload)
    if parseaddr(sender)[1].lower() != SENDER or subject.strip() != SUBJECT:
        return None
    auth = [h['value'].lower() for h in payload.get('headers', []) if h['name'].lower() == 'authentication-results']
    if not auth or not all(t in auth[0] for t in ('dkim=pass', 'dmarc=pass', 'header.from=invalidemail.com')):
        return None
    found = set()
    for text, links in mail_parts(payload):
        if not any(link.split('?')[0] == HOST + LOGIN for link in links):
            continue
        for name, value in re.findall(r'User Name:\s*(\S+)\s+Temporary Password:\s*(\S+)', ' '.join(text.split()), re.I):
            if name.casefold() == email.casefold() and 6 <= len(value) <= 60:
                found.add(value)
    return found.pop() if len(found) == 1 else None


def wait_for_access(flow):
    started = flow.account.registration_requested_at()
    if not started:
        flow.stop('The MassCareers account is waiting for registration confirmation.')
    email = flow.account.email
    value, _ = flow.inbox.wait(
        datetime.fromisoformat(started), f'from:{SENDER} subject:"{SUBJECT}"',
        lambda payload: temporary_password(payload, email), None, None, {'tenant_host': MASS}, None, 0)
    if not value:
        flow.stop('Check the MassCareers registration email for your temporary password.')
    return value


def _page(flow, title, paths):
    page = flow.page
    try:
        page.wait_for_function('(name) => document.title === name && !!document.querySelector("form#dialogTemplate-dialogForm")',
                               arg=title, timeout=9000)
        page.locator('form#dialogTemplate-dialogForm input[type=button]:visible').first.wait_for(timeout=8000)
    except TimeoutError:
        pass
    if check(flow) not in paths or page.title() != title:
        flow.stop('MassCareers did not show the expected ' + title + ' page.')
    if page.locator('input[type=checkbox]:visible,input[type=radio]:visible').count():
        flow.stop('Check the extra options on the MassCareers account page.')


def _login(flow):
    _page(flow, 'Login', (LOGIN,))
    redirects = parse_qs(urlsplit(flow.page.url).query).get('redirectionURI', [])
    if len(redirects) != 1 or not same_job(redirects[0], flow.posting):
        flow.stop('MassCareers sign-in points to a different job.')


def _register(flow):
    page = flow.page
    click(flow, page.locator('#' + DIALOG + 'login-register'), 'New User')
    _page(flow, 'New User Registration', (LOGIN, REGISTER))
    if page.locator('input[type=password]').count():
        flow.stop('Review the new account requirements on MassCareers.')
    for name in ('userName', 'email', 'emailConfirm'):
        page.locator('#' + DIALOG + name).fill(flow.account.email)
    # This portal emails a temporary password before it lets the applicant set one.
    flow.account.fill_password([], creating=True)
    flow.account.mark('registration_pending')
    click(flow, page.locator('#' + DEFAULT), 'Register')
    _page(flow, 'Registration Confirmation', (REGISTER,))
    click(flow, page.locator('#' + DEFAULT), 'OK')
    _login(flow)


def _fill_secret(flow, field, value):
    control = flow.page.locator(f'input[type=password]#{DIALOG}{field}:visible')
    if control.count() != 1:
        flow.stop('Check the password field on MassCareers.')
    try:
        control.fill(value)
    except Exception:
        flow.stop('Could not enter the MassCareers temporary password.')


def _change(flow, temporary):
    page = flow.page
    _page(flow, 'Change Password', (PASSWORD,))
    _fill_secret(flow, 'oldPassword', temporary)
    flow.account.fill_password([page.locator('#' + DIALOG + key + ':visible')
                                for key in ('newPassword1', 'confirmPassword1')], creating=False)
    click(flow, page.locator('#' + DEFAULT), 'OK')
    _page(flow, 'Security Question', (QUESTIONS,))
    flow.account.mark('created')


def _attachments(flow):
    page = flow.page
    form = page.locator('form#editTemplateMultipart-editForm')
    if (check(flow) not in (FLOW, '/careersection/ex/jobapply.ftl')
            or page.locator('span.flowstatus').all_inner_texts()[:1] not in (['Step 7 out of 10'], ['Step 8 out of 11'])
            or form.count() != 1 or form.locator('input[type=file]').count() != 1
            or form.locator('input[type=file]').evaluate('e => e.files.length') != 0
            or form.locator('input:checked').count() != 2 or form.locator('[id$=":selectionid"]:checked').count() != 1
            or form.locator('[id$=":resumeselectionid"]:checked').count() != 1
            or not re.search(r'(?<![\w.-])resume\.pdf(?![\w.-])', form.inner_text())):
        flow.stop('Check the résumé selected in MassCareers File Attachments.')
    field = FormField(id='mass_resume_selection', name='resumeselectionid', type='text', required=True,
                      raw_type='attachment', label='Selected résumé attachment')
    selected = Answer(value='resume.pdf', source='document', needs_review=False,
                      reason='Selected by name in the employer’s file list.')
    draft = flow.draft([field], 'File Attachments', prepare=lambda values: values.update({field.id: selected.model_dump()}))
    status = 'filled' if draft.answers[field.id].value == selected.value else 'unverified'
    flow.report([field], draft, [dict(id=field.id, label=field.label, value=selected.value, status=status)])
    if page.title() != 'File Attachments':
        flow.stop('MassCareers changed the file attachment step.')
    click(flow, form.locator('input[type=button]#' + RESUME), 'Save and Continue')


def remaining(flow):
    page = flow.page
    if page.title() == 'File Attachments':
        _attachments(flow)
    check(flow)
    if page.title() == 'Electronic Signature':
        flow.stop('MassCareers requires your handwritten-equivalent signature to certify your answers and authorize '
                  'a background investigation. Review the statement and sign it yourself. Nothing was submitted.')
    flow.stop('Continue this application in the MassCareers portal. Check the remaining questions before submitting.')


def run(flow):
    page, account = flow.page, flow.account
    if account.host != MASS or account.email != flow.profile['email'] or page.url != flow.posting.apply_url:
        flow.stop('Check the MassCareers posting and account email.')
    flow.optional_licenses = not re.search(r'\b(?:licen[sc]|certificat|credential)', page.locator('body').inner_text(), re.I)
    start = HOST + '/careersection/ex/jobapply.ftl?job=' + requisition(flow.posting)
    page.goto(start, wait_until='domcontentloaded', timeout=20000)
    if page.title() == 'Privacy Agreement':
        if (not same_job(page.url, flow.posting) or not flow.cfg.confirm_policy_reading
                or flow.profile.get('answer_preferences', {}).get('agree_acknowledgements') is False
                or page.locator('input[type=checkbox],input[type=radio]').count()):
            flow.stop('Check the MassCareers privacy agreement.')
        click(flow, page.locator('#' + AGREE), 'I Accept')
    _login(flow)
    if account.status() is None:
        _register(flow)
    temporary = wait_for_access(flow) if account.status() == 'registration_pending' else None
    page.locator('#' + DIALOG + 'login-name1').fill(account.email)
    if temporary:
        _fill_secret(flow, 'login-password', temporary)
    else:
        account.fill_password([page.locator('#' + DIALOG + 'login-password:visible')], creating=False)
    click(flow, page.locator('#' + DIALOG + 'login-defaultCmd'), 'Login')
    if temporary:
        _change(flow, temporary)
    if check(flow) == QUESTIONS:
        _page(flow, 'Security Question', (QUESTIONS,))
        recovery(flow)
    try:
        page.wait_for_function("() => !!document.querySelector('span.flowstatus')", timeout=20000)
    except TimeoutError:
        check(flow)
        flow.stop('MassCareers did not open the expected application after sign-in.')
    if check(flow) != '/careersection/ex/jobapply.ftl' or not same_job(page.url, flow.posting):
        flow.stop('MassCareers opened a different job.')
    account.mark('signed_in')
    parse_resume(flow, 'Resume Upload')
    from .taleo_steps import run_steps
    return run_steps(flow)

"""Taleo's account dialogs post their command through JSF."""
from urllib.parse import parse_qs, urlsplit

LOGIN = r"""(
    location.origin === 'https://tas-starbucks.taleo.net' &&
    location.pathname === '/careersection/iam/accessmanagement/login.jsf' &&
    document.title === 'Login' && button.matches('input[type=button]#dialogTemplate-dialogForm-login-defaultCmd') &&
    button.form?.id === 'dialogTemplate-dialogForm' && button.value === 'Submit' &&
    button.getAttribute('onclick')?.includes('iamSecuredLogin.jss') &&
    button.form.querySelector('input[type=password]#dialogTemplate-dialogForm-login-password')
)"""

CONTROL = r"""(
    location.hostname.endsWith('.taleo.net') &&
    ((location.host === 'tas-starbucks.taleo.net' && location.pathname === '/careersection/1000222ef/jobapply.ftl'
        && document.title === 'Privacy Statement'
        && button.matches('form#dialogTemplate-dialogForm')
        && button.querySelector('input[name=jsfCmdId]')?.value === 'dialogTemplate-dialogForm-StatementBeforeAuthentificationContent-ContinueButton')
    || (location.pathname === '/careersection/200/jobapply.ftl' &&
        button.matches('form#et-ef') && document.title === 'Privacy Agreement')
    || (['/careersection/200/jobapply.ftl','/careersection/careersection/candidateacquisition/flow.jsf'].includes(location.pathname) &&
        button.matches('form#editTemplateMultipart-editForm') && document.title === 'Resume Parsing')
    || (location.host === 'cookcountyil.taleo.net' &&
        ['/careersection/200/jobapply.ftl','/careersection/careersection/candidateacquisition/flow.jsf'].includes(location.pathname) &&
        button.matches('form#et-ef') && ['Candidate Personal Information', 'Additional Information',
          'Qualifications'].includes(document.title) &&
        /^Step [234] out of 11$/.test(document.querySelector('span.flowstatus')?.innerText || '') &&
        button.querySelector('input[name=jsfCmdId]')?.value === 'et-ef-content-ftf-saveContinueCmd' &&
        button.querySelector('#et-ef-content-ftf-saveContinueCmd')?.value === 'Save and Continue')
    || ['/careersection/iam/accessmanagement/login.jsf','/careersection/iam/accessmanagement/register.jsf'].includes(location.pathname) &&
    button.matches('form#dialogTemplate-dialogForm'))
)"""


def write(request, origin):
    target = urlsplit(request.url)
    if (request.method != 'POST' or target.scheme != 'https' or target.netloc != urlsplit(origin).netloc
            or not target.netloc.endswith('.taleo.net') or not request.is_navigation_request()
            or request.frame.parent_frame is not None):
        return False
    source = urlsplit(request.frame.url)
    flow = '/careersection/careersection/candidateacquisition/flow.jsf'
    mime = request.headers.get('content-type', '')
    if mime.startswith('multipart/form-data;'):
        return (source.scheme == 'https' and source.netloc == target.netloc == 'cookcountyil.taleo.net'
                and source.path in ('/careersection/200/jobapply.ftl', flow)
                and target.path == flow and not target.query and resume_step(request))
    if not mime.startswith('application/x-www-form-urlencoded'):
        return False
    if target.path == '/careersection/careersection/privacyagreement/statementBeforeAuthentification.jsf':
        return (source.scheme == 'https' and source.netloc == target.netloc and not target.query
                and (source.netloc, source.path) in {('tas-starbucks.taleo.net', '/careersection/1000222ef/jobapply.ftl')}
                and parse_qs(request.post_data or '', keep_blank_values=True).get('jsfCmdId') ==
                    ['dialogTemplate-dialogForm-StatementBeforeAuthentificationContent-ContinueButton'])
    if target.path == flow:
        if (source.scheme == 'https' and source.netloc == target.netloc == 'cookcountyil.taleo.net'
                and source.path in ('/careersection/200/jobapply.ftl', flow) and not target.query
                and wizard_step(parse_qs(request.post_data or '', keep_blank_values=True))):
            return True
        return (source.scheme == 'https' and source.netloc == target.netloc
                and source.path == '/careersection/200/jobapply.ftl'
                and parse_qs(request.post_data or '').get('jsfCmdId') == [
                    'et-ef-content-flowTemplate-LegalDisclaimerPage-legalDisclaimerContinueButton'])
    base = '/careersection/iam/accessmanagement/'
    recovery = '/careersection/careersection/accessmanagement/'
    if source.netloc != target.netloc or source.scheme != 'https' or source.path not in (base + 'login.jsf', base + 'register.jsf'):
        return False
    body = parse_qs(request.post_data or '', keep_blank_values=True)
    controls = {
        'login.jsf': 'login-defaultCmd',
        'iamSecuredRegister.jss': 'defaultCmd',
        'register.jsf': 'defaultCmd',
        'iamSecuredLogin.jss': 'login-defaultCmd',
    }
    if target.path == base + 'login.jsf' and body.get('jsfCmdId') == ['dialogTemplate-dialogForm-login-register']:
        return True
    return any(target.path == base + path and body.get('jsfCmdId') == ['dialogTemplate-dialogForm-' + cmd]
               for path, cmd in controls.items())


def wizard_step(body):
    return (body.get('jsfCmdId') == ['et-ef-content-ftf-saveContinueCmd']
            and all(body.get(k) == [''] for k in ('vmAction', 'action', 'jsfCmdParams', 'akAlertCmd'))
            and not any('submit' in key.lower() or 'sendmejobs' in key.lower() or 'finaliz' in key.lower()
                        for key in body)
            and ((any(key.endswith('_personal_info_FirstName') for key in body)
                  and any(key.endswith('_personal_info_EmailAddress') for key in body))
                 or any(key.endswith('_basicprofile_UDFBasicProfile_PreviousCookCountyEmployee') for key in body)
                 or any('-preq-' in key and key.endswith(':questionNo') and key[:-11] + '-qr' in body
                        for key in body)))


def resume_step(request):
    from email.parser import BytesParser
    mime = request.headers['content-type']
    message = BytesParser().parsebytes(b'Content-Type: ' + mime.encode() + b'\r\n\r\n' + (request.post_data_buffer or b''))
    values = {}
    files = []
    for part in message.walk():
        key = part.get_param('name', header='content-disposition')
        if key:
            if key in values:
                return False
            if part.get_filename():
                if not key.endswith('ResumeParsingBlock-UploadResumeBlock-ResumeUploadInputFile') or not part.get_payload(decode=True).startswith(b'%PDF-'):
                    return False
                files.append(key)
            values[key] = part.get_payload()
    return (all(values.get(k) == '' for k in ('vmAction', 'action', 'jsfCmdParams'))
            and ((not files and values.get('jsfCmdId') == '') or
                 (len(files) == 1 and values.get('jsfCmdId') == 'editTemplateMultipart-editForm-content-ftf-saveContinueCmd'))
            and any(k.endswith('ResumeParsingBlock-UploadResumeBlock-resumeUploadRadio') for k in values))

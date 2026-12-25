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
    ((((location.host === 'tas-starbucks.taleo.net' && location.pathname === '/careersection/1000222ef/jobapply.ftl'
          && document.title === 'Privacy Statement')
        || (location.host === 'massanf.taleo.net' && location.pathname === '/careersection/ex/jobapply.ftl'
          && document.title === 'Privacy Agreement')) && button.matches('form#dialogTemplate-dialogForm')
        && button.querySelector('input[name=jsfCmdId]')?.value === 'dialogTemplate-dialogForm-StatementBeforeAuthentificationContent-ContinueButton')
    || (location.host === 'massanf.taleo.net' && location.pathname === '/careersection/iam/accessmanagement/changePassword.jsf'
        && document.title === 'Change Password' && button.matches('form#dialogTemplate-dialogForm')
        && button.querySelector('input[name=jsfCmdId]')?.value === 'dialogTemplate-dialogForm-defaultCmd'
        && button.querySelectorAll('input[type=password]').length === 3)
    || (location.host === 'massanf.taleo.net'
        && ['/careersection/careersection/accessmanagement/changeQuestionsAnswers.jsf',
            '/careersection/iam/accessmanagement/changeQuestionsAnswers.jsf'].includes(location.pathname)
        && document.title === 'Security Question' && button.matches('form#dialogTemplate-dialogForm')
        && button.querySelector('input[name=jsfCmdId]')?.value === 'dialogTemplate-dialogForm-defaultCmd'
        && button.querySelectorAll('input[type=password]').length === 4)
    || (location.pathname === '/careersection/200/jobapply.ftl' &&
        button.matches('form#et-ef') && document.title === 'Privacy Agreement')
    || (location.host === 'massanf.taleo.net'
        && ['/careersection/ex/jobapply.ftl','/careersection/careersection/candidateacquisition/flow.jsf'].includes(location.pathname)
        && button.matches('form#editTemplateMultipart-editForm') && document.title === 'Resume Upload'
        && document.querySelector('span.flowstatus')?.innerText === 'Step 1 out of 11')
    || (location.host === 'massanf.taleo.net'
        && ['/careersection/ex/jobapply.ftl','/careersection/careersection/candidateacquisition/flow.jsf'].includes(location.pathname)
        && button.matches('form#editTemplateMultipart-editForm') && document.title === 'File Attachments'
        && button.querySelector('input[name=jsfCmdId]')?.value === 'editTemplateMultipart-editForm-content-ftf-saveContinueCmd'
        && ['Step 7 out of 10','Step 8 out of 11'].includes(document.querySelector('span.flowstatus')?.innerText))
    || (['/careersection/200/jobapply.ftl','/careersection/careersection/candidateacquisition/flow.jsf'].includes(location.pathname) &&
        button.matches('form#editTemplateMultipart-editForm') && document.title === 'Resume Parsing')
    || (location.host === 'massanf.taleo.net'
        && ['/careersection/ex/jobapply.ftl','/careersection/careersection/candidateacquisition/flow.jsf'].includes(location.pathname)
        && button.matches('form#et-ef') && ['Personal Information','General Questions','Job Specific Questions',
            'Education','Employment History','Licenses and Certifications'].includes(document.title)
        && /^Step (?:[2-7] out of 11|[1-6] out of 10)$/.test(document.querySelector('span.flowstatus')?.innerText || '')
        && button.querySelector('input[name=jsfCmdId]')?.value === 'et-ef-content-ftf-saveContinueCmd'
        && button.querySelector('#et-ef-content-ftf-saveContinueCmd')?.value === 'Save and Continue')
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
        if source.netloc == target.netloc == 'massanf.taleo.net':
            return (source.scheme == 'https' and source.path in ('/careersection/ex/jobapply.ftl', flow)
                    and target.path == flow and not target.query and resume_step(request, attachments=True))
        return (source.scheme == 'https' and source.netloc == target.netloc == 'cookcountyil.taleo.net'
                and source.path in ('/careersection/200/jobapply.ftl', flow)
                and target.path == flow and not target.query and resume_step(request))
    if not mime.startswith('application/x-www-form-urlencoded'):
        return False
    if target.path == '/careersection/careersection/privacyagreement/statementBeforeAuthentification.jsf':
        return (source.scheme == 'https' and source.netloc == target.netloc and not target.query
                and (source.netloc, source.path) in {('tas-starbucks.taleo.net', '/careersection/1000222ef/jobapply.ftl'),
                                                   ('massanf.taleo.net', '/careersection/ex/jobapply.ftl')}
                and parse_qs(request.post_data or '', keep_blank_values=True).get('jsfCmdId') ==
                    ['dialogTemplate-dialogForm-StatementBeforeAuthentificationContent-ContinueButton'])
    if target.path == flow:
        if (source.scheme == 'https' and source.netloc == target.netloc == 'massanf.taleo.net'
                and source.path in ('/careersection/ex/jobapply.ftl', flow) and not target.query):
            values = parse_qs(request.post_data or '', keep_blank_values=True)
            if any(k.endswith('_certification_Certification') for k in values):
                return continuation(values) and all(v == [''] for k, v in values.items()
                    if k.endswith(('_certification_Certification', '_certification_numberId', '_certification_organization')))
            if all(any(k.endswith('_experience_' + field) for k in values)
                   for field in ('Employer', 'JobFunction', 'BeginDate.month', 'BeginDate.year')):
                return continuation(values) and not any('PermissionToContact' in k for k in values)
            if all(any(k.endswith('_education_' + field) for k in values)
                   for field in ('Institution', 'Program', 'StudyLevel')):
                return continuation(values)
            return (wizard_step(values)
                    and (any(k.endswith('_CWMA_STATE') for k in values) or any('-preq-' in k or '-koq-' in k for k in values)))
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
    if (source.netloc == target.netloc == 'massanf.taleo.net' and source.scheme == 'https'
            and source.path in (recovery + 'changeQuestionsAnswers.jsf', base + 'changeQuestionsAnswers.jsf')
            and not target.query and target.path in (recovery + 'iamSecuredChangeQuestionAnswer.jss',
                                                   base + 'changeQuestionsAnswers.jsf')):
        body = parse_qs(request.post_data or '', keep_blank_values=True)
        return (body.get('jsfCmdId') == ['dialogTemplate-dialogForm-defaultCmd']
                and all(body.get(k) == [''] for k in ('vmAction', 'jsfCmdParams'))
                and not body.get('action')
                and not any('submit' in key.lower() for key in body)
                and all(sum(k.endswith(f'-{i}-{part}') for k in body) == 1 for i in (0, 1)
                        for part in ('question', 'hiddenAnswer', 'answerConfirm')))
    if (source.netloc == target.netloc == 'massanf.taleo.net' and source.scheme == 'https'
            and source.path == base + 'changePassword.jsf' and not target.query
            and target.path in (base + 'iamSecuredChangePassword.jss', base + 'changePassword.jsf')):
        body = parse_qs(request.post_data or '', keep_blank_values=True)
        return (body.get('jsfCmdId') == ['dialogTemplate-dialogForm-defaultCmd']
                and all(body.get(k) == [''] for k in ('vmAction', 'jsfCmdParams'))
                and not body.get('action')
                and not any('submit' in key.lower() for key in body)
                and all('dialogTemplate-dialogForm-' + key in body
                        for key in ('oldPassword', 'newPassword1', 'confirmPassword1')))
    if source.netloc != target.netloc or source.scheme != 'https' or source.path not in (base + 'login.jsf', base + 'register.jsf'):
        return False
    body = parse_qs(request.post_data or '', keep_blank_values=True)
    if target.path == base + 'registerAccessCodeConfirm.jsf':
        return (target.netloc == 'massanf.taleo.net' and not target.query
                and source.path == base + 'register.jsf'
                and body.get('jsfCmdId') == ['dialogTemplate-dialogForm-defaultCmd']
                and not body.get('action') and all(body.get(k) == [''] for k in ('vmAction', 'jsfCmdParams')))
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


def continuation(body):
    return (body.get('jsfCmdId') == ['et-ef-content-ftf-saveContinueCmd']
            and all(body.get(k) == [''] for k in ('vmAction', 'action', 'jsfCmdParams', 'akAlertCmd'))
            and not any('submit' in key.lower() or 'sendmejobs' in key.lower() or 'finaliz' in key.lower()
                        or 'esignature' in key.lower()
                        for key in body))


def wizard_step(body):
    return (continuation(body)
            and ((any(key.endswith('_personal_info_FirstName') for key in body)
                  and any(key.endswith('_personal_info_EmailAddress') for key in body))
                 or any(key.endswith('_basicprofile_UDFBasicProfile_PreviousCookCountyEmployee') for key in body)
                 or any(('-preq-' in key or '-koq-' in key) and key.endswith(':questionNo') and key[:-11] + '-qr' in body
                        for key in body)))


def resume_step(request, attachments=False):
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
    if attachments and not files and any(k.endswith('AttachedFilesBlock-uploadedFile') and not v for k,v in values.items()):
        return (values.get('jsfCmdId') == 'editTemplateMultipart-editForm-content-ftf-saveContinueCmd'
                and all(values.get(k) == '' for k in ('vmAction', 'action', 'jsfCmdParams', 'akAlertCmd'))
                and not any('submit' in k.lower() for k in values)
                and all(sum('AttachedFilesBlock-' in k and k.endswith(suffix) and v == 'on'
                            for k, v in values.items()) == 1 for suffix in (':selectionid', ':resumeselectionid')))
    return (all(values.get(k) == '' for k in ('vmAction', 'action', 'jsfCmdParams'))
            and ((not files and values.get('jsfCmdId') == '') or
                 (len(files) == 1 and values.get('jsfCmdId') == 'editTemplateMultipart-editForm-content-ftf-saveContinueCmd'))
            and any(k.endswith('ResumeParsingBlock-UploadResumeBlock-resumeUploadRadio') for k in values))

"""Limit SAP account navigation to the posting's recruiting tenant."""
import json
import re
from urllib.parse import parse_qs, urlsplit

CONTROL = r"""(
    ['https://career2.successfactors.eu','https://career4.successfactors.com'].includes(location.origin)
    && ((location.pathname === '/portalcareer'
        && button.matches('form[id^="form_"][enctype="multipart/form-data"]')
        && new URL(button.action).origin === location.origin && new URL(button.action).pathname === '/upload'
        && button.elements.length === 1 && button.elements[0].matches('input[type=file][name=fileData1]'))
    || location.pathname === '/career'
    && button.matches('form#careerform,form#careerform button')
    && ((button.matches('form#careerform') && new URL(button.action).origin === location.origin
            && new URL(button.action).pathname === '/portalcareer'
            && !button.querySelector('input:not([type=hidden]),button,select,textarea')
            && button.querySelector('input[name=career_ns][value=job_application]'))
        || (button.form || button).querySelector('#fbclc_pwd[type=password]')
            && (button.id === 'careerform' || button.id === 'fbclc_createAccountButton' && text(button) === 'Create Account')
        || (button.form || button).querySelector('#password[type=password]')
            && (button.id === 'careerform' || text(button) === 'Sign In')))
)"""

TENANTS = {
    'jobs.bostonscientific.com': ('career4.successfactors.com', 'BScientific'),
    'jobs.cargill.com': ('career2.successfactors.eu', 'cargill'),
}
READ_CALLS = {
    'pwdPolicyControllerProxy.getPasswordPolicy',
    'rcmDpcsControllerProxy.getDpscStatementByTypeAndCountry',
}

FORM_FIELDS = set("""
    career_company site isInternalUser jobPipeline referral_key career_job_req_id clientId socialApply
    newCandidate career_email_url isGlobeDropdown jobAlertController_jobAlertId jobAlertController_jobAlertName
    jlsummary_sort_col jlsummary_sort_dir navBarLevel subNavBarLevel navBarLevelParam subNavBarLevelParam
    rcm_site_locale rcm_site_locale_flag rcm_site_locale_confirmMsg selected_lang prev_locale_dateFormat
    requestParams login_ns fbcs_keyword fbcs_dept fbcs_div fbcs_loc career_ns
""".split())
REGISTRATION_FIELDS = set("""
    isMiddleNameRequired otpPageIdentifier userMsgReq ssoUserInfo fbclc_userName fbclc_emailConf fbclc_pwd
    fbclc_pwdConf fbclc_fName fbclc_lName fbclc_country fbclc_dpcsId fbclc_createAccountButton brandUrl
    company fbclc_phoneNumber fbclc_ituCode
""".split())


def document(request, dest, host):
    frame = request.frame.parent_frame
    if (not frame or frame.parent_frame or not request.is_navigation_request()
            or request.frame.url != 'about:blank' or dest.scheme != 'https' or dest.netloc != host
            or dest.fragment or dest.path != '/upload'
            or not re.fullmatch('https://' + re.escape(host) + r'/portalcareer\?_s\.crb=[^&]+', frame.url)):
        return False
    allowed = set("""name componentId responseHandler _s.crb module groupid multiattachlistname attributeid
        attachmentType candidateId applicationId candSearchPermissionStatus candSecKey manualcandidateSecKey appSecKey isHybridPageEnabled
        entityType drsEntityType drsCandidateId drsEntityId seamName""".split())
    q = parse_qs(dest.query, keep_blank_values=True)
    if (not q.keys() <= allowed or any(len(v) != 1 for v in q.values()) or '_s.crb' not in q
            or q.get('name') != ['rcm2AttachmentController'] or q.get('seamName') != q.get('name')
            or q.get('attachmentType') != ['RESUME'] or q.get('responseHandler') != ['handleResponse']
            or q.get('entityType') != ['jobApplication']):
        return False
    return pdf(request, b'fileData1')


def pdf(request, name):
    boundary = re.fullmatch(r'multipart/form-data; boundary=([a-zA-Z0-9-]+)', request.headers.get('content-type', ''))
    if not boundary:
        return False
    data = (request.post_data_buffer or b'').split(b'--' + boundary[1].encode())
    return (len(data) == 3 and data[0] == b'' and data[2] == b'--\r\n'
            and data[1].startswith(b'\r\nContent-Disposition: form-data; name="' + name + b'"; filename="resume.pdf"'
                                   b'\r\nContent-Type: application/pdf\r\n\r\n%PDF-'))


APPLICATIONS = '/rest/recruiting/careerservice/application/v1/candidateApplications'
PATCH_FIELDS = {'candidateProfile', 'resume', 'sysCandidateQuestions', 'sysStatusSetId',
                'sysApplicationId', 'applicationSysState', 'draftId', 'coverLetter', '@draft'}


def remember(request, dest, attr='_judge_sap_draft'):
    frame = request.frame
    page = getattr(frame, 'page', None)
    if not page:
        return

    def observe(response):
        if response.request != request:
            return
        page.remove_listener('response', observe)
        if response.status == 204 and dest.path.startswith(APPLICATIONS + '/'):
            number = dest.path.split('/')[-1]
        elif response.status == 200 and dest.path == APPLICATIONS:
            location = response.headers.get('location', '')
            prefix = APPLICATIONS.removeprefix('/rest') + '/'
            if not location.startswith(prefix):
                return
            number = location.removeprefix(prefix)
        else:
            return
        if number.isdecimal():
            setattr(frame, attr, (frame.url, number))

    page.on('response', observe)


def patch_draft(request, dest):
    number = dest.path.split('/')[-1]
    if (not number.isdecimal() or dest.path != APPLICATIONS + '/' + number or dest.query
            or getattr(request.frame, '_judge_sap_draft', None) != (request.frame.url, number)
            or request.is_navigation_request() or request.headers.get('content-type', '').split(';')[0] != 'application/json'):
        return False
    try:
        data = json.loads(request.post_data or '', object_pairs_hook=unique)
    except ValueError:
        return False
    return (isinstance(data, dict) and data.keys() == PATCH_FIELDS
            and data['@draft'] is True and data['applicationSysState'] == 'DRAFT'
            and data['sysApplicationId'] == int(number) and type(data['draftId']) is int
            and isinstance(data['candidateProfile'], dict)
           )


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def draft_start(request, dest):
    if re.fullmatch(r'/rest/recruiting/careerservice/application/v1/candidateApplications/[0-9]+', dest.path):
        return (not dest.query and not request.is_navigation_request()
                and request.headers.get('content-type', '').split(';')[0] == 'application/json'
                and request.post_data == '{"@draft":true}')
    if (request.is_navigation_request() or dest.path != '/rest/recruiting/careerservice/application/v1/candidateApplications'
            or not re.fullmatch(r'jobRequisitionId=\d+&candidateId=\d+', dest.query)
            or request.headers.get('content-type', '').split(';')[0] != 'application/json'):
        return False
    def parse(pairs):
        if len({name for name, _ in pairs}) != len(pairs):
            raise ValueError
        return dict(pairs)
    try:
        data = json.loads(request.post_data or '', object_pairs_hook=parse)
    except ValueError:
        return False
    if (not isinstance(data, dict) or data.get('applicationSysState') != 'DRAFT'
            or data.get('@draft') is not True or set(data) != {'candidateProfile','resume','@draft','applicationSysState'}):
        return False
    return (isinstance(data['resume'], dict) and set(data['resume']) == {'id'}
            and isinstance(data['candidateProfile'], dict) and data['candidateProfile'].keys() <=
            {'lastModifiedDate','firstName','lastName','contactEmail','cellPhone','country','state',
             'customWorkSample','outsideWorkExperience','education','languages'})


def write(request, origin):
    job = urlsplit(origin)
    if job.scheme != 'https' or job.netloc not in TENANTS or not re.fullmatch('/job/[^/]+/[0-9]+/?', job.path):
        return False
    host, company = TENANTS[job.netloc]
    dest, page = urlsplit(request.url), urlsplit(request.frame.url)
    if request.method == 'POST' and dest.path == '/upload':
        return document(request, dest, host)
    if (request.method not in ('POST','PATCH','PUT') or request.frame.parent_frame is not None
            or any(u.scheme != 'https' or u.netloc != host for u in (dest, page)) or page.path not in ('/career', '/portalcareer')):
        return False
    if request.method == 'PUT':
        match = re.fullmatch('jobApplicationId=([0-9]+)', dest.query)
        return bool(match and host == 'career4.successfactors.com' and not request.frame.parent_frame
                    and dest.path == '/rest/recruiting/careerservice/experience/v1/candidateApplicationState'
                    and not request.is_navigation_request() and not dest.fragment
                    and getattr(request.frame, '_judge_sap_draft', None) == (request.frame.url, match[1])
                    and request.headers.get('content-type', '').split(';')[0] == 'application/json'
                    and re.fullmatch(r'\{"wizardStep":[1-7]\}', request.post_data or ''))
    if request.method == 'PATCH':
        return (host == 'career4.successfactors.com' and page.path == '/portalcareer'
                and not dest.fragment and patch_draft(request,dest))
    if page.path == '/portalcareer':
        if (host == 'career4.successfactors.com' and re.fullmatch(r'_s\.crb=[^&]+', page.query)
                and not dest.fragment and draft_start(request, dest)):
            remember(request,dest)
            return True
        if (re.fullmatch(r'/rest/recruiting/careerservice/application/v1/candidate/[0-9]+/resume', dest.path)
                and re.fullmatch(r'_s\.crb=[^&]+', page.query) and not request.is_navigation_request()
                and not dest.query and not dest.fragment):
            return pdf(request, b'file')
        if (request.headers.get('content-type', '').split(';')[0] != 'text/plain'
                or not re.fullmatch(r'_s\.crb=[^&]+', page.query)):
            return False
        lines = (request.post_data or '').splitlines()
        data = dict(line.split('=', 1) for line in lines)
        call = data.get('c0-scriptName', '') + '.' + data.get('c0-methodName', '')
        return (call in {'rcmHybridJobApplicationControllerProxy.getJobApplication',
                         'picklistControllerProxy.getPicklistByPageWithExcludeOption', 'picklistControllerProxy.getLabelByPickListOptionId', 'sessionTimeoutControllerProxy.getSessionTimeoutConfigs'} and data.get('callCount') == '1'
                and len(lines) == len(data) and not any(re.match(r'c[1-9]', key) for key in data)
                and dest.path == '/xi/ajax/remoting/call/plaincall/' + call + '.dwr')
    if dest.path == '/portalcareer':
        if (not request.is_navigation_request()
                or request.headers.get('content-type', '').split(';')[0] != 'application/x-www-form-urlencoded'
                or not all(re.fullmatch(r'_s\.crb=[^&]+', u.query) for u in (page, dest))):
            return False
        body = parse_qs(request.post_data or '', keep_blank_values=True, strict_parsing=True)
        names = FORM_FIELDS - {'login_ns', 'isInternalUser', 'requestParams', 'fbcs_keyword', 'fbcs_dept', 'fbcs_div', 'fbcs_loc'}
        number = body.get('career_job_req_id', [''])[0]
        if body.get('login_ns') == ['login']:
            return (body.keys() == names | {'brandUrl', 'company', 'username', 'requestParams', 'login_ns'}
                    and re.fullmatch('[0-9]+', number) is not None and body['company'] == body['career_company'] == [company]
                    and body['career_job_req_id'] == [number] and body['career_ns'] == ['job_application']
                    and body['jobPipeline'] == ['Direct'] and body['newCandidate'] == ['']
                    and not any(value for k, v in body.items() if k.startswith('jobAlert') for value in v))
        return (body.keys() == names | {'brandUrl', 'company'} and re.fullmatch('[0-9]+', number) is not None
                and body['company'] == [company, company] and body['career_company'] == [company]
                and body['career_job_req_id'] == [number, number] and body['career_ns'] == ['job_application'] * 2
                and body['jobPipeline'] == ['Direct', 'Direct'] and body['newCandidate'] == ['']
                and not any(value for k, v in body.items() if k.startswith('jobAlert') for value in v))
    query = parse_qs(page.query)
    if query.get('company') != [company] or query.get('career_ns') != ['job_application']:
        return False
    if request.headers.get('content-type', '').split(';')[0] == 'text/plain':
        lines = (request.post_data or '').splitlines()
        data = dict(line.split('=', 1) for line in lines)
        call = data.get('c0-scriptName', '') + '.' + data.get('c0-methodName', '')
        return (call in READ_CALLS and data.get('callCount') == '1' and len(lines) == len(data)
                and not any(re.match(r'c[1-9]', key) for key in data)
                and dest.path == '/xi/ajax/remoting/call/plaincall/' + call + '.dwr')
    if (request.headers.get('content-type', '').split(';')[0] != 'application/x-www-form-urlencoded'
            or not request.is_navigation_request() or dest.path != '/career'
            or list(parse_qs(dest.query, keep_blank_values=True)) != ['_s.crb']):
        return False
    body = parse_qs(request.post_data or '', strict_parsing=True, keep_blank_values=True)
    if 'login_ns' not in query:
        return (body.keys() <= FORM_FIELDS | {'username', 'password', 'company', 'brandUrl', 'career_os', 'loginFlowRequired'}
                and body.get('career_company') == body.get('company') == [company]
                and body.get('career_job_req_id') == query.get('career_job_req_id')
                and bool(re.fullmatch(r'\d+', body.get('career_job_req_id', [''])[0]))
                and body.get('career_ns') == ['job_application'] * 2 and body.get('login_ns') == ['']
                and body.get('loginFlowRequired') == ['true'] and body.get('career_os') == ['']
                and bool(body.get('username', [''])[0] and body.get('password', [''])[0])
                and all(len(v) == 1 for key, v in body.items() if key != 'career_ns')
                and not any(value for k, v in body.items() if k.startswith('jobAlert') for value in v))
    return (body.keys() <= FORM_FIELDS | REGISTRATION_FIELDS
            and body.get('career_company') == body.get('company') == [company]
            and body.get('career_job_req_id') == query.get('career_job_req_id')
            and bool(re.fullmatch(r'\d+', body.get('career_job_req_id', [''])[0]))
            and body.get('career_ns') == ['job_application'] * 2
            and query.get('login_ns') == body.get('login_ns') == ['register']
            and body.get('fbclc_createAccountButton') == ['']
            and body.get('fbclc_userName') == body.get('fbclc_emailConf') and 'fbclc_pwd' in body
            and body.get('fbclc_pwd') == body.get('fbclc_pwdConf')
            and all(len(v) == 1 for key, v in body.items() if key != 'career_ns')
            and not any(value for k, v in body.items() if k.startswith('jobAlert') for value in v))

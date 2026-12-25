"""Open the external SAP career form for the displayed job requisition."""
from dataclasses import dataclass
import hashlib
import json
import re
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from playwright.sync_api import TimeoutError as PlaywrightTimeout

from .profile_import import STATE_ABBREVIATIONS
from .ats_schema import FormField, Option


TENANTS = {
    'jobs.cargill.com': ('career2.successfactors.eu', 'cargill'),
    'jobs.bostonscientific.com': ('career4.successfactors.com', 'BScientific'),
}


@dataclass(frozen=True)
class Requisition:
    host: str
    company: str
    number: str

    @property
    def url(self):
        params = urlencode(dict(company=self.company, career_ns='job_application',
                                career_job_req_id=self.number, jobPipeline='Direct'))
        return f'https://{self.host}/career?{params}'

    def matches(self, url, *, registration=False):
        link = urlsplit(url)
        params = parse_qs(link.query, keep_blank_values=True)
        return (link.scheme == 'https' and link.netloc == self.host and link.path == '/career'
                and params.get('company') == [self.company]
                and params.get('career_job_req_id') == [self.number]
                and params.get('career_ns') == ['job_application']
                and (not registration or params.get('login_ns') == ['register']))

    def check(self, page):
        if (not self.matches(page.url)
                or page.locator('#careerform input#career_company').input_value() != self.company
                or page.locator('#careerform input#career_job_req_id').input_value() != self.number):
            raise ValueError('SuccessFactors changed the employer or job. Check the posting before continuing.')


def requisition(page, posting):
    url = urlsplit(page.url)
    job = re.fullmatch(r'/job/[^/]+/([0-9]+)/?', url.path)
    if (not job or page.url != posting.apply_url or url.scheme != 'https' or url.netloc != posting.host
            or posting.host not in TENANTS):
        raise ValueError('Open the original employer posting to check its SuccessFactors sign-in.')
    host, company = TENANTS[posting.host]
    metadata = '\n'.join(page.locator('script:not([src])').all_text_contents())
    labels = set(re.findall(r'\bRequisition ID:\s*([0-9]+)\b', page.locator('body').inner_text(), re.I))
    numbers = set(re.findall(r'"internalId"\s*:\s*"(\d+)-[a-z]{2}_[A-Z]{2}"', metadata))
    if (len(labels) != 1 or labels != numbers
            or set(re.findall(r'''"ssoCompanyId"\s*:\s*['"]([^'"]+)['"]''', metadata)) != {company}
            or set(re.findall(r'''"ssoUrl"\s*:\s*['"]([^'"]+)['"]''', metadata)) != {'https://' + host}
            or not re.search(r'\bjobID\s*:\s*' + job[1] + r'\b', metadata)):
        raise ValueError('Could not match the SuccessFactors job number to this posting.')
    return Requisition(host, company, labels.pop())


def register(flow, job):
    page, profile = flow.page, flow.profile
    link = page.get_by_role('link', name='Create an account', exact=True)
    target = urljoin(page.url, link.get_attribute('href'))
    if not job.matches(target, registration=True):
        flow.stop('The Create Account link does not match the selected employer and job.')
    page.goto(target, wait_until='load', timeout=40000)
    flow.challenge()
    job.check(page)
    if not job.matches(page.url, registration=True):
        flow.stop('The employer did not open the expected registration page.')
    if not profile.get('answer_preferences', {}).get('agree_acknowledgements'):
        flow.stop('Review the employer’s required privacy agreement to create your account.')
    form = page.locator('form#careerform')
    for field, key in [('userName', 'email'), ('emailConf', 'email'), ('fName', 'first_name'), ('lName', 'last_name')]:
        if not profile.get(key):
            flow.stop('Complete your name and email to create this account.')
        form.locator('#fbclc_' + field).fill(profile[key])
    if profile.get('country') != 'United States':
        flow.stop('Check your country of residence on the employer account page.')
    if form.locator('#fbclc_phoneNumber').is_visible():
        digits = re.sub(r'\D', '', profile.get('phone') or '')
        if not re.fullmatch(r'1?\d{10}', digits):
            flow.stop('Check the phone number for this account.')
        form.locator('#fbclc_ituCode').select_option(value='US')
        form.locator('#fbclc_phoneNumber').fill(digits[-10:])
    form.locator('#fbclc_country').select_option(value='US')
    for box in form.locator('input[type=checkbox]:visible').all():
        box.uncheck()
    form.locator('#dataPrivacyId').click()
    dialog = page.get_by_role('dialog').filter(has_text=re.compile('Data Privacy (Consent )?Statement', re.I))
    dialog.get_by_role('button', name='Accept', exact=True).click(timeout=15000)
    dialog.wait_for(state='hidden')
    flow.challenge()
    job.check(page)
    if not form.locator('#fbclc_dpcsId').input_value() or form.locator('input[type=checkbox]:checked').count():
        flow.stop('Review the required privacy agreement and optional subscriptions.')
    flow.account.fill_password([form.locator('#fbclc_pwd'), form.locator('#fbclc_pwdConf')], creating=True, length=18)
    form.locator('#fbclc_pwdConf').blur()
    flow.account.mark('registration_pending')
    form.locator('#fbclc_createAccountButton').click()


def run(flow):
    page = flow.page
    job = requisition(page, flow.posting)
    headings = page.locator('h1:visible').all_inner_texts()
    if len(headings) == 1 and not flow.card['job'].get('title'):
        flow.card['job'] = dict(flow.card['job'], title=re.sub(r'^Title:\s*', '', headings[0]).strip())
    page.goto(job.url, wait_until='domcontentloaded', timeout=50000)
    flow.challenge()
    job.check(page)
    if page.locator('#cookie-reject').is_visible():
        page.locator('#cookie-reject').click()
    if page.locator('#careerform #password[type=password]').is_visible():
        if not flow.account or flow.account.host != flow.posting.host or flow.account.email != flow.profile.get('email'):
            flow.stop('Sign in with the candidate account for this employer.')
        if flow.account.status() in (None, 'reserved'):
            register(flow, job)
        else:
            form = page.locator('form#careerform')
            form.locator('#username').fill(flow.profile['email'])
            flow.account.fill_password([form.locator('#password')], creating=False)
            form.get_by_role('button', name='Sign In', exact=True).click()
    return application(flow, job)


TRANSFER = set("""
    career_company site jobPipeline referral_key career_job_req_id clientId socialApply newCandidate
    career_email_url isGlobeDropdown jobAlertController_jobAlertId jobAlertController_jobAlertName
    jlsummary_sort_col jlsummary_sort_dir navBarLevel subNavBarLevel navBarLevelParam subNavBarLevelParam
    rcm_site_locale rcm_site_locale_flag rcm_site_locale_confirmMsg selected_lang prev_locale_dateFormat
    career_ns company brandUrl
""".split())
AUTH = TRANSFER | set('isInternalUser requestParams login_ns fbcs_keyword fbcs_dept fbcs_div fbcs_loc'.split())
SIGNUP = AUTH | set("""
    isMiddleNameRequired otpPageIdentifier userMsgReq ssoUserInfo fbclc_userName fbclc_emailConf fbclc_pwd
    fbclc_pwdConf fbclc_fName fbclc_lName fbclc_country fbclc_dpcsId fbclc_createAccountButton
    fbclc_phoneNumber fbclc_ituCode
""".split())
SIGNIN = AUTH | {'username', 'password', 'career_os', 'loginFlowRequired'}
POLICY = {'pwdPolicyControllerProxy.getPasswordPolicy',
          'rcmDpcsControllerProxy.getDpscStatementByTypeAndCountry'}
LOOKUP = {'rcmHybridJobApplicationControllerProxy.getJobApplication',
          'picklistControllerProxy.getPicklistByPageWithExcludeOption',
          'picklistControllerProxy.getLabelByPickListOptionId',
          'sessionTimeoutControllerProxy.getSessionTimeoutConfigs'}


def read_call(dest, data, methods):
    lines = data.splitlines()
    if not lines or not all('=' in line for line in lines):
        return False
    args = dict(line.split('=', 1) for line in lines)
    call = args.get('c0-scriptName', '') + '.' + args.get('c0-methodName', '')
    return (len(args) == len(lines) and args.get('callCount') == '1'
            and call in methods and not dest.query
            and dest.path == '/xi/ajax/remoting/call/plaincall/' + call + '.dwr'
            and all(re.fullmatch(r'callCount|page|httpSessionId|scriptSessionId|batchId|'
                                 r'c0-(scriptName|methodName|id|e[0-9]+|param[0-9]+)', key) for key in args))


def resume_upload(request, dest):
    parent = request.frame.parent_frame
    if not parent or parent.parent_frame or request.frame.url != 'about:blank' or not request.is_navigation_request():
        return False
    source = urlsplit(parent.url)
    params = parse_qs(dest.query, keep_blank_values=True)
    if (source.scheme != 'https' or source.netloc != dest.netloc or source.path != '/portalcareer'
            or not re.fullmatch(r'_s\.crb=[^&]+', source.query)
            or params.get('attachmentType') != ['RESUME'] or params.get('entityType') != ['jobApplication']
            or params.get('name') != params.get('seamName') or params.get('name') != ['rcm2AttachmentController']
            or params.get('responseHandler') != ['handleResponse'] or '_s.crb' not in params
            or params.keys() - set('''name componentId responseHandler _s.crb module groupid multiattachlistname
                    attributeid attachmentType candidateId applicationId candSearchPermissionStatus candSecKey manualcandidateSecKey appSecKey
                    isHybridPageEnabled entityType drsEntityType drsCandidateId drsEntityId seamName'''.split())
            or any(len(v) != 1 for v in params.values())):
        return False
    return pdf_only(request, b'fileData1')


def pdf_only(request, field):
    mime = request.headers.get('content-type', '')
    boundary = re.fullmatch(r'multipart/form-data; boundary=([a-zA-Z0-9-]+)', mime)
    if not boundary:
        return False
    body = request.post_data_buffer or b''
    sep = b'--' + boundary[1].encode()
    return (body.count(sep) == 2 and body.endswith(sep + b'--\r\n')
            and body.startswith(sep + b'\r\nContent-Disposition: form-data; name="' + field + b'"; filename="resume.pdf"'
                                      b'\r\nContent-Type: application/pdf\r\n\r\n%PDF-'))


APPLICATIONS = '/rest/recruiting/careerservice/application/v1/candidateApplications'
PATCH_FIELDS = {'candidateProfile', 'resume', 'sysCandidateQuestions', 'sysStatusSetId',
                'sysApplicationId', 'applicationSysState', 'draftId', 'coverLetter', '@draft'}


def bind_response(request, dest, attr='_sap_draft'):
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


def patch_draft(request, dest, email=None):
    number = dest.path.split('/')[-1]
    if (not number.isdecimal() or dest.path != APPLICATIONS + '/' + number or dest.query
            or getattr(request.frame, '_sap_draft', None) != (request.frame.url, number)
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
            and (not email or data['candidateProfile'].get('contactEmail') == email))


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def new_draft(request, dest, email=None):
    if re.fullmatch(r'/rest/recruiting/careerservice/application/v1/candidateApplications/[0-9]+', dest.path):
        return (not dest.query and not request.is_navigation_request()
                and request.headers.get('content-type', '').split(';')[0] == 'application/json'
                and request.post_data == '{"@draft":true}')
    if (dest.path != '/rest/recruiting/careerservice/application/v1/candidateApplications'
            or not re.fullmatch('jobRequisitionId=[0-9]+&candidateId=[0-9]+', dest.query)
            or request.is_navigation_request() or request.headers.get('content-type', '').split(';')[0] != 'application/json'):
        return False
    try:
        data = json.loads(request.post_data or '', object_pairs_hook=unique)
    except ValueError:
        return False
    allowed = set('''lastModifiedDate firstName lastName contactEmail cellPhone country state customWorkSample
                     outsideWorkExperience education languages'''.split())
    return (isinstance(data, dict) and data.keys() == {'candidateProfile', 'resume', '@draft', 'applicationSysState'}
            and data['applicationSysState'] == 'DRAFT' and data['@draft'] is True
            and isinstance(data['resume'], dict) and data['resume'].keys() == {'id'}
            and isinstance(data['candidateProfile'], dict) and data['candidateProfile'].keys() <= allowed
            and (not email or data['candidateProfile'].get('contactEmail') == email))


def allowed_write(request, posting, email=None):
    if posting.host not in TENANTS or request.method not in ('POST','PATCH','PUT'):
        return False
    host, company = TENANTS[posting.host]
    dest = urlsplit(request.url)
    if dest.scheme != 'https' or dest.netloc != host or dest.fragment:
        return False
    if request.method == 'PUT':
        match = re.fullmatch('jobApplicationId=([0-9]+)', dest.query)
        return bool(match and host == 'career4.successfactors.com' and not request.frame.parent_frame
                    and dest.path == '/rest/recruiting/careerservice/experience/v1/candidateApplicationState'
                    and not request.is_navigation_request() and not dest.fragment
                    and getattr(request.frame, '_sap_draft', None) == (request.frame.url, match[1])
                    and request.headers.get('content-type', '').split(';')[0] == 'application/json'
                    and re.fullmatch(r'\{"wizardStep":[1-7]\}', request.post_data or ''))
    if request.method == 'PATCH':
        page = urlsplit(request.frame.url)
        return (host == 'career4.successfactors.com' and page.netloc == host and not request.frame.parent_frame
                and page.scheme == 'https' and page.path == '/portalcareer' and patch_draft(request, dest, email))
    if dest.path == '/upload':
        return resume_upload(request, dest)
    source = urlsplit(request.frame.url)
    if request.frame.parent_frame or source.scheme != 'https' or source.netloc != host:
        return False
    if (source.path == '/portalcareer' and re.fullmatch(r'_s\.crb=[^&]+', source.query)
            and not request.is_navigation_request() and not dest.query
            and re.fullmatch(r'/rest/recruiting/careerservice/application/v1/candidate/[0-9]+/resume', dest.path)):
        return pdf_only(request, b'file')
    if (host == 'career4.successfactors.com' and source.path == '/portalcareer'
            and re.fullmatch(r'_s\.crb=[^&]+', source.query) and new_draft(request, dest, email)):
        bind_response(request, dest)
        return True
    data = request.post_data or ''
    mime = request.headers.get('content-type', '').split(';')[0]
    session = re.fullmatch(r'_s\.crb=[^&]+', source.query)
    if source.path == '/portalcareer':
        return bool(session and mime == 'text/plain' and read_call(dest, data, LOOKUP))
    if source.path != '/career':
        return False
    params = parse_qs(source.query)
    number = params.get('career_job_req_id', [''])[0]
    job = Requisition(host, company, number)
    if mime == 'text/plain':
        return job.matches(request.frame.url, registration=True) and read_call(dest, data, POLICY)
    if (mime != 'application/x-www-form-urlencoded' or not request.is_navigation_request()
            or not re.fullmatch(r'_s\.crb=[^&]+', dest.query)):
        return False
    try:
        values = parse_qs(data, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        return False
    if (values.get('career_company') != [company] or values.get('newCandidate', ['']) != ['']
            or any(v for k, vs in values.items() if k.startswith('jobAlert') for v in vs)):
        return False
    if dest.path == '/portalcareer' and session:
        # This empty, hidden form is the login redirect. The actual application posts from /portalcareer.
        existing = values.keys() == TRANSFER
        copies = 2 if existing else 1
        number = values.get('career_job_req_id', [''])[0]
        return (number.isdecimal() and values.get('career_job_req_id') == [number] * copies
                and values.get('company') == [company] * copies and values.get('jobPipeline') == ['Direct'] * copies
                and values.get('career_ns') == ['job_application'] * copies
                and (existing or (values.keys() == TRANSFER | {'requestParams', 'login_ns', 'username'}
                                  and values['login_ns'] == ['login'] and (not email or values['username'] == [email]))))
    if (dest.path != '/career' or not number.isdecimal() or not job.matches(request.frame.url)
            or values.get('company') != [company] or values.get('career_job_req_id') != [number]
            or values.get('career_ns') != ['job_application'] * 2
            or any(len(v) != 1 for k, v in values.items() if k != 'career_ns')):
        return False
    if values.get('login_ns') == ['']:
        return (not params.get('login_ns') and values.keys() <= SIGNIN
                and values.get('loginFlowRequired') == ['true'] and values.get('career_os') == ['']
                and bool(values.get('username', [''])[0] and values.get('password', [''])[0])
                and (not email or values['username'] == [email]))
    return (values.keys() <= SIGNUP and job.matches(request.frame.url, registration=True)
            and values.get('login_ns') == ['register'] and values.get('fbclc_createAccountButton') == ['']
            and values.get('fbclc_userName') == values.get('fbclc_emailConf') and 'fbclc_userName' in values
            and (not email or values['fbclc_userName'] == [email])
            and values.get('fbclc_pwd') == values.get('fbclc_pwdConf') and 'fbclc_pwd' in values)


FIELDS = """rows => rows.flatMap(row => {
    const label = row.querySelector(':scope > label');
    const control = row.querySelector('input:not([type=hidden]),textarea,select,[role=radiogroup]');
    if (row.matches('.instructionField,.attachmentField')) return [];
    const text = e => (e?.innerText || '').replace(/\\s+/g, ' ').trim();
    const question = text(label);
    const options = [...row.querySelectorAll('.radioLabel')].map(text);
    const type = control?.role === 'radiogroup' ? 'radio' : control?.role || control?.type;
    return [{control_id: control?.id, raw_type:type, label:question.replace(/^\\*\\s*|:$/g,''),
             required: question.startsWith('*') || !!control?.required || control?.getAttribute('aria-required')==='true',
             name: control?.name, options}];
})"""


def widget(page, field):
    return page.locator(f'form#careerform [id="{field.control_id}"]')


def menu(page, field):
    control = widget(page, field)
    button = control.locator('..').locator('[id$="_selectButton"]')
    button.focus()
    button.click()
    items = page.locator('[role=option]:visible')
    items.first.wait_for(timeout=9000)
    return items


def questions(flow):
    page = flow.page
    rows = page.locator('form#careerform .RCMFormField:visible').evaluate_all(FIELDS)
    fields = []
    for item in rows:
        raw = item.get('raw_type')
        if not (item.get('label') and re.fullmatch(r'[0-9]+:[a-zA-Z_]*', item.get('control_id', ''))):
            flow.stop('Check the unrecognized SuccessFactors question on the application page.')
        kind = {'radio': 'single_select', 'combobox': 'single_select', 'checkbox': 'boolean',
                'text': 'text', 'textarea': 'textarea'}.get(raw)
        if not kind:
            flow.stop(f'Check the employer’s “{item["label"][:90]}” control.')
        options = item.pop('options')
        item['name'] = item.get('name') or item['control_id']
        field = FormField(id='sap_' + item['control_id'].replace(':', '_'), type=kind, **item)
        if raw == 'combobox':
            current = widget(page, field).input_value().strip()
            if field.label in ('Country', 'State/Province') and current and current != 'No Selection':
                options = [current]
            else:
                items = menu(page, field)
                options = [s.strip() for s in items.all_inner_texts() if s.strip() and s.strip() != 'No Selection']
                page.keyboard.press('Escape')
                items.first.wait_for(state='hidden')
        if kind == 'single_select':
            if field.required and not options or len(options) != len(set(options)):
                flow.stop(f'Check the choices for “{field.label[:90]}”.')
            field.options = [Option(value=value, label=value) for value in options]
        fields.append(field)
    return fields


def ui_options(page, control):
    label = json.dumps(control.get_attribute('aria-label'), ensure_ascii=False)
    current = page.locator(f'input[aria-label={label}]:visible')
    button = page.locator('ui5-input-xweb-dynamic-content').filter(has=current).locator('button[role=button]:visible')
    options = page.locator('li[role=option]:visible')
    for timeout in (1700, 1700, 2400, 4000):
        control.click()
        button.click()
        try:
            options.first.wait_for(timeout=timeout)
            return options
        except PlaywrightTimeout:
            page.keyboard.press('Escape')
    raise ValueError('Could not load the employer’s full list of choices.')


def ui_fields(page, title, *, source=False):
    fields, controls = [], {}
    selector = ('ui5-input-xweb-dynamic-content input[id=inner]:visible, '
                'ui5-textarea-xweb-dynamic-content textarea:visible, [role=radiogroup]:visible')
    for control in page.locator(selector).all():
        label = control.get_attribute('aria-label')
        if (label == 'Source') != source:
            continue
        if not label or not control.is_enabled():
            raise ValueError('Check the employer’s unlabeled or disabled application control.')
        required = control.get_attribute('aria-required') == 'true'
        pick = control.evaluate('e=>e.getRootNode().host.showSuggestions')
        options = []
        if control.get_attribute('role') == 'radiogroup':
            values = control.locator('[role=radio]').evaluate_all("els=>els.map(e=>e.getAttribute('aria-label'))")
            if not all(values) or not values or len(values) != len(set(values)):
                raise ValueError('Check the choices on the employer’s application.')
            options = [Option(value=x, label=x) for x in values]
            raw, kind = 'radio', 'single_select'
        elif pick:
            raw, kind = 'combobox', 'single_select'
            if label == 'Country' and control.input_value():
                choices = [control.input_value()]
            else:
                items = ui_options(page, control)
                choices = items.all_inner_texts()
                page.keyboard.press('Escape')
                items.first.wait_for(state='hidden')
            if not choices or len(set(choices)) != len(choices):
                raise ValueError('The employer did not show distinct choices for this question.')
            options = [Option(value=x, label=x) for x in choices]
        else:
            raw = kind = 'textarea' if control.evaluate("e=>e.localName==='textarea'") else 'text'
        field_id = 'sap_' + hashlib.sha256((title + label).encode()).hexdigest()[:20]
        fields.append(FormField(id=field_id, name=label, type=kind, label=label, required=required,
                                raw_type=raw, options=options))
        controls[field_id] = control
    return fields, controls


def related_experience(title, rows):
    """Count overlapping months once, only for roles with documented software development."""
    from .interview_resume import experience_years, history

    if not re.search(r'\bsoftware (?:engineer|developer)\b', title, re.I):
        return None
    related = set()
    for row in rows:
        if not row['key'].startswith('experience.'):
            continue
        text = str(row['value'])
        if (re.search(r'\b(?:software (?:engineer|developer)|programmer|web developer)\b', text, re.I)
                or re.search(r'\b(?:built|developed|programmed|coded|implemented)\b.{0,100}\b'
                             r'(?:software|app|website|web application|api|python|javascript|engine)\b', text, re.I)):
            related.add(row['key'].split('.')[1])
    matching = [row for row in rows if row['key'].startswith('experience.') and row['key'].split('.')[1] in related]
    if not matching:
        return None
    return experience_years(history(matching)[0])


def profile_values(flow, fields, values):
    from .apply_deck import review_profile
    from .deck_answers import salary_answer, us_work_without_sponsorship

    candidate = review_profile(flow.store, flow.scope)
    citizen = candidate and candidate[2]['interview'].get('work_authorization.status') == 'us_citizen'
    mapping = {'First Name (Given Name)': 'first_name', 'Last Name (Family Name)': 'last_name',
               'First Name': 'first_name', 'Last Name': 'last_name', 'Email': 'email', 'Primary Phone': 'phone',
               'Mobile Phone': 'phone', 'Address 1': 'street_address', 'Country': 'country',
               'Region/State': 'state', 'City': 'city', 'Postal Code': 'postal_code'}
    for field in fields:
        answer = values[field.id]
        if answer['source'] == 'job_answer':
            continue
        key = mapping.get(field.label)
        if key and (value := flow.profile.get(key)):
            if key == 'state':
                value = next((state for state, abbreviation in STATE_ABBREVIATIONS.items() if abbreviation == value), value)
            if field.options:
                matches = [o.value for o in field.options if o.label.casefold() == value.casefold()]
                if len(matches) != 1:
                    continue
                value = matches[0]
            answer.update(value=value, source='profile.' + key, needs_review=False, reason='Saved profile.')
        text = ' '.join(field.label.casefold().split())
        options = {o.label.casefold(): o.value for o in field.options}
        if citizen and us_work_without_sponsorship(flow.profile):
            target = ''
            if re.fullmatch(r'if yes above, is your right to work based solely on your possession of a student visa '
                            r'or a visa sponsored by a third[- ]party employer\?', text):
                target = 'no' if 'no' in options else 'no or does not apply'
            elif (text == 'are you an f1 student who has or will be applying for cpt, opt or stem opt?'
                  or text.startswith('do you now, or will you in the future, require immigration sponsorship')
                  or text.startswith('will you now or in the future need sponsorship or assistance')):
                target = 'no'
            elif text == 'what is your current visa status? choose not applicable if you do not require sponsorship.':
                target = 'not applicable'
            elif (text == 'do you currently have legal work authorization to work in the united states?'
                  or text.startswith('this role is not eligible for employer-sponsored work authorization now or in the future.')
                  and 'you confirm that you are authorized to work for any employer in the united states indefinitely' in text
                  and 'without requiring sponsorship, transfer, or immigration support' in text):
                target = 'yes'
            if target in options:
                answer.update(value=options[target], needs_review=False,
                              source='profile.interview.work_authorization.status',
                              reason='Confirmed US citizenship and work authorization.')
        if not answer['value'] and field.required and candidate:
            job = flow.card['job']
            minimum = re.fullmatch(r'do you have a minimum of (\d+) years? of related work experience\?', text)
            if minimum and set(options) == {'yes', 'no'} and flow.profile.get('answer_preferences', {}).get('draft_unverified'):
                years = related_experience(job.get('title', ''), candidate[2]['rule_rows'])
                if years is not None:
                    answer.update(value=options['yes' if years >= int(minimum[1]) else 'no'],
                                  source='experience draft', needs_review=True,
                                  reason=f'Dated software development work shows about {years:g} years. Check related roles.')
            if text == 'what are your base salary expectations?' and field.type in ('text', 'textarea'):
                proposal = salary_answer(field, text, job, flow.cfg)
                if proposal.value:
                    answer.update(proposal.model_dump(), needs_review=True)
        if field.label in ('Source', 'Source Detail') and not answer['value']:
            choice = 'job posting' if field.label == 'Source' else 'linkedin'
            if choice in options:
                answer.update(value=options[choice], needs_review=True, source='source proposal',
                              reason='Check how you found the job posting.')
        if (text == 'self-disclosure of oig exclusion and federal government debarment'
                or text.startswith('have you signed a confidentiality, non-competition, non-solicitation')):
            if answer['source'] not in ('answer memory', 'saved_answer', 'confirmed_equivalent', 'profile.response'):
                answer.update(value=None, reason='Confirm this legal eligibility answer yourself.', needs_review=True)
        if (text == 'veteran status' and not answer['value']
                and str(flow.disclosures.get('veteran', '')).casefold() == 'not a protected veteran'
                and 'i choose not to self identify' in options):
            answer.update(value=options['i choose not to self identify'], source='review draft', needs_review=True,
                          reason='Your protected veteran status does not establish military service. Check this choice.')
        if field.label == 'SMS Opt In':
            answer.update(value=None, needs_review=False, reason='Optional notifications are left off.')
        if field.type == 'boolean' and flow.profile.get('answer_preferences', {}).get('agree_acknowledgements'):
            if (field.label == 'I Acknowledge' and field.name == 'rcm_criminalConvictionAcknowledgement'
                    or field.label.startswith('I confirm I have attached my resume to this application')
                    and any(r['id'] == 'sap_resume' and r['status'] == 'filled' for r in flow.rows)):
                answer.update(value='Yes', source='standing rule', needs_review=True, reason='Required acknowledgement.')


def ui_fill(flow, fields, controls, draft):
    page = flow.page
    for field in fields:
        value = draft.answers[field.id].value
        control = controls[field.id]
        if not value:
            continue
        if field.raw_type == 'radio':
            control.get_by_role('radio', name=value, exact=True).click()
            continue
        if control.input_value() == value:
            continue
        if field.options:
            if value not in {o.value for o in field.options}:
                flow.stop('The selected answer does not appear on the employer’s list.')
            choices = ui_options(page, control)
            target = choices.filter(has_text=re.compile('^' + re.escape(value) + '$'))
            target.first.wait_for(timeout=3000)
            if target.count() != 1:
                flow.stop(f'Check the employer’s choices for “{field.label[:80]}”.')
            target.click()
            choices.first.wait_for(state='hidden')
            control.press('Tab')
        else:
            control.click()
            control.fill('')
            control.press_sequentially(value, delay=15)
            control.press('Tab')
    page.wait_for_timeout(450)
    rows = []
    for field in fields:
        control = controls[field.id]
        if field.raw_type == 'radio':
            selected = control.locator('[role=radio][aria-checked=true]')
            actual = selected.get_attribute('aria-label') if selected.count() == 1 else ''
        else:
            actual = control.input_value()
        status = ('filled' if actual and actual == draft.answers[field.id].value
                  and control.get_attribute('aria-invalid') != 'true' else 'unverified')
        rows.append(dict(id=field.id, label=field.label, value=actual, status=status))
    flow.report(fields, draft, rows)


def check_application(flow, job):
    page = flow.page
    current = urlsplit(page.url)
    if (current.scheme != 'https' or current.netloc != job.host or current.path != '/portalcareer'
            or not re.fullmatch(r'_s\.crb=[^&]+', current.query)):
        flow.stop('Sign in to the selected employer’s SuccessFactors portal.')
    for field, value in [('career_company', job.company), ('career_job_req_id', job.number),
                         ('career_ns', 'job_application')]:
        observed = page.locator(f'form#careerform input[name="{field}"]').evaluate_all('els=>els.map(e=>e.value)')
        if set(observed) != {value}:
            flow.stop('The employer changed the job number. Check the posting before continuing.')


def application(flow, job):
    page = flow.page
    final = page.locator('form#careerform [id$="_submitBtn"][role=button]:visible')
    getting_started = page.locator('ui5-file-uploader-xweb-dynamic-content input[type=file]:visible')
    step = page.locator('[role=listitem][aria-current=true]:visible')
    try:
        final.or_(getting_started).or_(step).first.wait_for(timeout=55000)
    except PlaywrightTimeout:
        flow.challenge()
        flow.stop('SuccessFactors did not open the application. Check the account sign-in or verification screen.')
    flow.challenge()
    check_application(flow, job)
    if flow.account and flow.account.status() != 'signed_in':
        flow.account.mark('signed_in')
    from .generic_fields import extract_fields
    if extract_fields(page):
        return flow.handoff_walk()
    if final.is_visible():
        if final.inner_text().strip() != 'Apply':
            flow.stop('Check the final action shown by this employer.')
        page.locator('[id$="_expandAllSections"]:visible').click()
        page.locator('form#careerform input[name=firstName]:visible').wait_for()
        verified = attachment(flow, modern=False)
        classic(flow)
        check_application(flow, job)
        if not verified:
            flow.stop('The employer shows a saved resume. Check its contents before continuing.')
        return flow.finish(page, final=final)
    return wizard(flow, job, step)


def saved_resume(page, label):
    """Check the previously attached PDF in memory. Chromium hides download bodies from Response.body()."""
    url = urlsplit(page.url)
    if url.scheme != 'https' or url.netloc != TENANTS['jobs.cargill.com'][0] or url.path != '/portalcareer':
        return None
    route_url = re.compile(r'^https://' + re.escape(url.netloc) + r'/attachmentdownload\?.+$')
    received = []

    def verify(route):
        request = route.request
        query = parse_qs(urlsplit(request.url).query, keep_blank_values=True)
        if (request.method != 'GET' or request.frame != page.main_frame or request.frame.url != page.url
                or set(query) != {'attachmentId', 'controllerName', 'moduleName', 'hashKey', 'dgp', '_s.crb'}
                or any(len(v) != 1 for v in query.values())):
            return route.abort()
        response = route.fetch(max_redirects=0)
        try:
            if (response.status != 200 or response.headers.get('content-type', '').split(';')[0] != 'application/pdf'
                    or not (content := response.body()).startswith(b'%PDF-')):
                return route.abort()
            received.append(hashlib.sha256(content).hexdigest())
            return route.fulfill(response=response)
        finally:
            response.dispose()

    page.route(route_url, verify)
    try:
        with page.expect_download(timeout=16000):
            label.click()
    except PlaywrightTimeout:
        return None
    finally:
        page.unroute(route_url, verify)
    return received[0] if len(received) == 1 else None


def attachment(flow, *, modern):
    page = flow.page
    field = FormField(id='sap_resume', name='resume', label='Resume/CV', type='file', raw_type='file',
                      required=True, file_upload=True)
    draft = flow.draft([field], 'Resume')
    path = flow.files.get('resume')
    if not path or draft.answers[field.id].value != 'resume':
        flow.stop('Select the resume you want to attach to this application.')
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if not data.startswith(b'%PDF-') or digest != flow.hashes.get('resume'):
        flow.stop('Check the selected PDF resume before continuing.')
    if modern:
        target = page.locator('ui5-file-uploader-xweb-dynamic-content input[type=file]:visible')
        label = page.get_by_text('resume.pdf', exact=True).filter(visible=True)
    else:
        doc = page.locator('.attachmentField').filter(has=page.get_by_text('Resume/CV', exact=True))
        label = doc.locator('[id$="_attachDownloadLabel"]').filter(has_text=re.compile(r'^resume\.pdf\b'))
    checksum = None
    if not modern and label.count() == 1:
        checksum = saved_resume(page, label)
        if checksum and checksum != digest:
            flow.stop('The resume on this account differs from the one you selected. Check the attachment.')
    if not label.count():
        if not modern:
            doc.locator('.addAttachments[role=button]').click()
            target = page.locator('input[type=file][name=fileData1]')
        with page.expect_response(lambda r: r.request.method == 'POST' and
                                  urlsplit(r.url).path.endswith('/resume' if modern else '/upload'),
                                  timeout=40000) as uploaded:
            target.set_input_files(dict(name='resume.pdf', mimeType='application/pdf', buffer=data))
        response = uploaded.value
        if not response.ok or data not in (response.request.post_data_buffer or b''):
            flow.stop('The employer did not confirm your resume upload.')
        checksum = digest
    label.first.wait_for(timeout=35000)
    if label.count() != 1:
        flow.stop('Check which resume is attached to the application.')
    flow.report([field], draft, [dict(id=field.id, label=field.label, status='filled', value=['resume.pdf'],
                                     sha256=checksum, verification='PDF matched' if checksum else 'filename only')])
    return bool(checksum)


def classic(flow):
    page = flow.page
    fields = questions(flow)
    draft = flow.draft(fields, 'Job application', prepare=lambda answers: profile_values(flow, fields, answers))
    for field in fields:
        value = draft.answers[field.id].value
        if not value:
            continue
        control = widget(page, field)
        if field.raw_type == 'radio':
            choice = control.get_by_role('radio', name=value, exact=True)
            if choice.get_attribute('aria-checked') != 'true':
                choice.click()
        elif field.raw_type == 'checkbox':
            if value not in ('Yes', 'No'):
                flow.stop(f'Check the answer for “{field.label[:80]}”.')
            control.set_checked(value == 'Yes')
        elif control.input_value() != value:
            if field.raw_type == 'combobox':
                options = menu(page, field)
                choice = options.filter(has_text=re.compile('^' + re.escape(value) + '$'))
                if choice.count() != 1:
                    flow.stop(f'Check the choices for “{field.label[:80]}”.')
                choice.click()
                options.first.wait_for(state='hidden')
            else:
                control.fill(value)
                control.blur()
    rows = []
    for field in fields:
        control = widget(page, field)
        if field.raw_type == 'radio':
            selected = control.locator('[role=radio][aria-checked=true]')
            value = selected.get_attribute('aria-labelledby') if selected.count() == 1 else ''
            actual = page.locator(f'label[id="{value}"]').inner_text() if value else ''
        elif field.raw_type == 'checkbox':
            actual = 'Yes' if control.is_checked() else 'No'
        else:
            actual = control.input_value()
        good = bool(actual and actual == draft.answers[field.id].value)
        rows.append(dict(id=field.id, label=field.label, value=actual, status='filled' if good else 'unverified'))
    flow.report(fields, draft, rows)


def wizard(flow, job, current):
    page = flow.page
    stages = ('Getting Started', 'Profile Information', 'Detailed Work Experience', 'Education')
    verified = False
    for index in range(8):
        flow.challenge()
        check_application(flow, job)
        current.wait_for(timeout=18000)
        stage = current.inner_text().strip().splitlines()[-1].removesuffix(' *')
        if index == 0 and stage != stages[0]:
            flow.stop('Open the first step to verify the resume on this application.')
        if stage == stages[0]:
            verified = attachment(flow, modern=True)
        elif stage == stages[1]:
            page.locator('input[aria-label="Email"]:visible').wait_for(timeout=15000)
            fields, controls = ui_fields(page, stage)
            draft = flow.draft(fields, stage, prepare=lambda answers: profile_values(flow, fields, answers))
            ui_fill(flow, fields, controls, draft)
        elif stage in ('Job-Specific Information', 'Additional Information'):
            if stage == 'Job-Specific Information':
                fields, controls = ui_fields(page, stage, source=True)
                draft = flow.draft(fields, stage, prepare=lambda answers: profile_values(flow, fields, answers))
                ui_fill(flow, fields, controls, draft)
                page.locator('input[aria-label="Source Detail"]:visible').wait_for()
            fields, controls = ui_fields(page, stage)
            draft = flow.draft(fields, stage, prepare=lambda answers: profile_values(flow, fields, answers))
            ui_fill(flow, fields, controls, draft)
        elif stage == 'Review':
            if not verified:
                flow.stop('The employer shows a saved resume. Check its contents before continuing.')
            button = page.get_by_role('button', name=re.compile('^(Apply|Submit|Submit Application)( Emphasized)?$', re.I))
            return flow.finish(page, final=button)
        elif stage in stages[2:]:
            if (not page.locator(f'button[aria-label="Add {stage}"]:visible').count()
                    or page.locator('input:visible, textarea:visible, [role=radio]:visible, [role=checkbox]:visible').count()):
                flow.stop(f'Check your {stage.lower()} on the employer page.')
        else:
            flow.stop(f'Check the questions in {stage}.')
        button = page.locator('button[aria-label="Next Emphasized"]:visible:enabled')
        try:
            button.wait_for(timeout=9000)
        except PlaywrightTimeout:
            flow.challenge()
            flow.stop(f'The employer requires more information on {stage}.')
        if (not button.evaluate("e=>e.getRootNode().host?.textContent.trim()==='Next'")
                or page.locator('input[aria-invalid=true]:visible').count()
                or not current.inner_text().strip().splitlines()[-1].startswith(stage)):
            flow.stop(f'Review the highlighted questions in {stage}.')
        button.click()
        try:
            current.filter(has_text=stage).wait_for(state='hidden', timeout=20000)
        except PlaywrightTimeout:
            flow.challenge()
            flow.stop(f'The employer did not advance past {stage}.')
    flow.stop('Check the employer’s remaining application steps.')

"""Playwright selector filling and readback. Only the approved executor owns submission."""
from datetime import date
import hashlib
import json
import mimetypes
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit
import re

from playwright.sync_api import Error as PlaywrightError, Locator, Page, Route, TimeoutError as PlaywrightTimeout

from . import greenhouse_guard
from .application_judgment import eligibility_question, normalize
from .ats_consent import pronouns_decline_text
from .ats_drafting import Draft, required_hispanic_disclosure
from .ats_education import ASHBY_EDUCATION, ashby_education_part, education_list, select_ashby_school, select_education
from .ats_schema import GREENHOUSE, GREENHOUSE_DATA_CONSENT, GREENHOUSE_DEMOGRAPHIC_CONSENT, ApplicationForm, FormField, coverage, required_groups, uses_dom
from .profile_import import STATE_ABBREVIATIONS, US_CODES
from .profile_projection import country_name

SUBMIT_GUARD = """document.addEventListener('submit',event=>{
    if (!window.__careerSubmitOnce) {event.preventDefault(); event.stopImmediatePropagation();}
},true)"""


ASHBY_LIVE_OPERATIONS = ('ApiCreateFileUploadHandle', 'ApiSetFormValue', 'ApiSetFormValueToFile')
ASHBY_UPLOAD_BUCKET = re.compile(r'ashbyhq-infra-prd-main-app-uploaded-files-[a-z0-9-]+\.s3\.[a-z0-9-]+\.amazonaws\.com')


def ashby_live_write(req) -> str:
    """Ashby writes needed by an approved live fill: 'graphql', 'bucket', or ''.

    The hosted form autosaves each answer (ApiSetFormValue) and uploads files through a
    presigned S3 form post. Neither submits an application; the submit operation stays guarded.
    """
    if req.method != 'POST':
        return ''
    p = urlsplit(req.url)
    if p.scheme != 'https':
        return ''
    if p.hostname == 'jobs.ashbyhq.com' and p.path == '/api/non-user-graphql':
        try:
            data = req.post_data_json
        except (ValueError, TypeError, PlaywrightError):
            return ''
        if not isinstance(data, dict) or data.get('operationName') not in ASHBY_LIVE_OPERATIONS:
            return ''
        query = str(data.get('query', ''))
        ops = re.findall(r'\b(?:mutation|query)\s+(\w+)', query)
        if ops != [data['operationName']] or re.search(r'submit|application(?!Form)', query, re.I):
            return ''
        return 'graphql'
    if (ASHBY_UPLOAD_BUCKET.fullmatch(p.netloc) and p.path in ('', '/') and not p.query
            and req.headers.get('content-type', '').startswith('multipart/form-data;')):
        return 'bucket'
    return ''


def captcha_widget_write(req) -> bool:
    p = urlsplit(req.url)
    if req.method != 'POST' or p.scheme != 'https':
        return False
    # Ashby's fraud check (SEON device telemetry) runs beside reCAPTCHA on Submit.
    if re.fullmatch(r'[0-9a-f]{32}\.seondnsresolve\.com', p.hostname or '') and p.path in ('', '/'):
        return True
    return (p.hostname in ('www.google.com', 'www.recaptcha.net')
            and p.path.startswith(('/recaptcha/api2/', '/recaptcha/enterprise/')))


def prepare_route(route: Route, apply_url: str, *, allowed_write=None, ashby_live=False, live_captcha=False) -> None:
    """Keep the document on this job. Permit reads and file transfer, never dispatch an application."""
    req = route.request
    p = urlsplit(req.url)
    if live_captcha and captcha_widget_write(req):
        # The employer's own reCAPTCHA widget must reach Google to mint its token. This
        # does not solve or bypass anything; a visible challenge still stops the run.
        route.continue_()
        return
    if ashby_live and urlsplit(apply_url).hostname == 'jobs.ashbyhq.com' and (kind := ashby_live_write(req)):
        if kind == 'bucket' or not allowed_write:
            route.continue_()
        else:
            allowed_write(route)
        return
    if req.is_navigation_request() and req.frame == req.frame.page.main_frame:
        if req.method != 'GET' or req.url.split('#')[0] != apply_url:
            route.abort()
            return
    if req.method not in ('GET', 'HEAD', 'OPTIONS'):
        # Hosted widgets can upload or presign a file before a human reviews the form.
        # Board application endpoints and arbitrary GraphQL mutations are never allowlisted.
        path = p.path.lower()
        upload = bool(re.search(r'/(?:upload(?:s)?|attachments?|presign(?:ed)?)(?:[./_-]|$)', path))
        signed_put = req.method == 'PUT' and 'x-amz-signature=' in p.query.lower()
        # Greenhouse's presigned form posts multipart bytes to its regional attachment
        # bucket root. The S3 policy lives in the form body rather than the query.
        greenhouse_file = (urlsplit(apply_url).hostname in GREENHOUSE and req.method == 'POST'
            and p.path in ('', '/') and not p.query and re.fullmatch(
                r'grnhse-prod-jben-(?:us-east-1|eu-central-1)\.s3\.amazonaws\.com', p.netloc)
            and req.headers.get('content-type', '').startswith('multipart/form-data;'))
        read_query = False
        if req.method == 'POST' and p.hostname == 'jobs.ashbyhq.com' and path == '/api/non-user-graphql':
            try:
                data = req.post_data_json
                read_query = isinstance(data, dict) and bool(re.match(r'^\s*query\s', data.get('query', ''))) and not re.search(r'\bmutation\b', data['query'])
            except (ValueError, TypeError, PlaywrightError):
                pass
        if not (p.scheme == 'https' and (signed_put or read_query or greenhouse_file or
                upload and req.method in ('POST', 'PUT') and not re.search(r'submit|/apply(?:/|$)|/applications?(?:/|$)|/postings/|/boards/', path))):
            route.abort()
            return
        if greenhouse_file:
            # Chromium owns the file-backed multipart stream and its progress
            # events. Replaying the intercepted request can lose the file part.
            route.continue_()
            return
        if allowed_write:
            allowed_write(route)
            return
    route.fallback()


class SelectorMissing(ValueError):
    pass


def _attr(key: str, value: str) -> str:
    return f'[{key}={json.dumps(value, ensure_ascii=False)}]'


def _controls(page: Page, form: ApplicationForm, field: FormField) -> Locator:
    if uses_dom(form.ats):
        matches = page.locator(_attr('data-career-field', field.id))
        if field.type == 'unsupported' or not matches.count():
            raise SelectorMissing('The employer changed this question.')
        return matches
    root = page.locator('#application-form') if form.ats == 'lever' else page
    controls = 'input:not([type=hidden],[type=submit],[type=button],[type=reset],[type=image],[type=password],[type=file]),textarea,select'
    if field.type == 'file':
        controls = 'input[type=file]'
    elif field.type == 'textarea':
        controls = 'textarea'
    elif field.raw_type in ('checkbox', 'radio'):
        controls = f'input[type={field.raw_type}]'
    native = f':is({controls})'
    if form.ats == 'ashby':
        if part := ashby_education_part(field):
            row = page.locator(_attr('data-field-path', ASHBY_EDUCATION))
            school = row.locator('input[role=combobox]')
            if row.count() != 1 or school.count() != 1:
                raise SelectorMissing('Cannot identify a unique employer education entry.')
            if part == 'school':
                return school
            if part.endswith(('-month', '-year')):
                date, unit = part.split('-')
                controls = row.locator(_attr('id', f'{ASHBY_EDUCATION}-{date}') + ' select')
                if controls.count() != 2:
                    if part.startswith('endDate-') and row.locator(_attr('id', ASHBY_EDUCATION + '-isCurrent')).is_checked():
                        raise SelectorMissing('End date is hidden for a current student.')
                    raise SelectorMissing('Cannot identify the employer education date controls.')
                return controls.nth(0 if unit == 'month' else 1)
            return row.locator('input' + _attr('id', field.name))
        group = page.locator(_attr('data-field-entry-id', field.control_id))
        if not group.count():
            group = page.locator(_attr('data-field-path', field.name))
        if field.type == 'phone' and group.locator('input[type=tel]').count():
            return group.locator('input[type=tel]')
        choices = group.locator('button[data-option][aria-pressed]:not([type=submit])')
        if choices.count():
            return choices
        if group.locator(native).count():
            return group.locator(native)
    if form.ats == 'greenhouse' and field.id == 'location' and field.control_id == 'candidate-location':
        return page.locator('#application-form').locator('input[role=combobox]' + _attr('id', field.control_id))
    if (form.ats == 'greenhouse' and field.name in (GREENHOUSE_DATA_CONSENT, GREENHOUSE_DEMOGRAPHIC_CONSENT)
            and field.control_id == field.name + '_1'):
        box = root.locator(native + _attr('id', field.control_id) + _attr('name', field.name) + '[value="1"]')
        if box.count() != 1:
            raise SelectorMissing('Cannot identify the approved data consent checkbox.')
        label = box.evaluate('''input => {
            if (input.labels.length !== 1) return '';
            const label = input.labels[0];
            return label.checkVisibility({visibilityProperty: true, opacityProperty: true}) ? label.innerText : '';
        }''')
        if ' '.join(label.split()).removesuffix('*').rstrip() != field.label:
            raise SelectorMissing('Employer data consent differs from the approved terms.')
        return box
    hints = [('name', field.name), ('id', field.control_id), ('id', field.id), ('data-qa', field.data_qa)]
    if field.control_id and field.id != field.name:
        hints.insert(0, ('id', field.control_id))
    if form.ats == 'greenhouse':
        hints.extend([('id', field.id.removesuffix('[]')), ('id', 'job_application_' + field.name),
                      ('name', f'job_application[{field.name}]')])
    for key, value in dict.fromkeys(hints):
        if value:
            matches = root.locator(native + _attr(key, value))
            if matches.count():
                return matches
    if field.label and field.id == field.name and not field.survey and not field.alternative_group:
        labelled = root.get_by_label(re.compile(r'^' + re.escape(field.label) + r'\s*[*✱]?$', re.I)).and_(root.locator(native))
        if labelled.count():
            return labelled
    raise SelectorMissing('No matching form control.')


def _kind(controls: Locator) -> str:
    kinds = controls.evaluate_all("els=>els.map(e=>e.matches('button[data-option]')?'choice':e.type || e.role)")
    if len(set(kinds)) != 1 or (len(kinds) != 1 and kinds[0] not in ('choice', 'radio', 'checkbox')):
        raise SelectorMissing('Ambiguous form control.')
    return kinds[0]


def _options(controls: Locator, field: FormField | None) -> list[dict]:
    options = controls.evaluate_all("""els=>els.map(e=>({value:e.dataset.option ?? e.value,
        checked:e.checked || e.getAttribute('aria-pressed')==='true',
        styled:e.hasAttribute('data-career-field') && !e.offsetWidth && e.labels?.length === 1,
        label:(e.tagName==='BUTTON'?e.innerText:Array.from(e.labels||[],l=>l.innerText).join(' ')).trim()}))""")
    # Native radios without explicit values all report "on". Their labels retain
    # the actual selection on readback, including when it changes after approval.
    values = [o['value'] for o in options]
    for option in options:
        option['key'] = option['value'] if values.count(option['value']) == 1 else option['label']
        if field and option['value'] == 'on':
            matches = [o.value for o in field.options if o.label.strip() == option['label']]
            if len(matches) == 1:
                option['key'] = matches[0]
    if len({o['key'] for o in options}) != len(options):
        raise SelectorMissing('Option identities are ambiguous.')
    return options


def lever_location(control):
    return control.evaluate("""e=>e.matches('.location-input') &&
        !!e.closest('.application-field')?.querySelector('.dropdown-results')""")


def read_lever_location(control, *, pin=False):
    return control.evaluate("""(e,pin)=>{
        const hidden=e.closest('.application-field').querySelector('input[name=selectedLocation],#selected-location');
        if(!hidden)return e.value;
        try {
            const location=JSON.parse(hidden.value);
            if(!location.id || location.name!==e.value || (!pin && e.__careerLocationId &&
                    location.id!==e.__careerLocationId))return '';
            if(pin)e.__careerLocationId=location.id;
            return location.name;
        } catch {return ''}
    }""", pin)


def _location_parts(text):
    parts = [s.strip() for s in text.split(',') if s.strip()]
    if not parts:
        return []
    return [parts[0].casefold(), *(country_name(STATE_ABBREVIATIONS.get(s.title(), s)).casefold()
                                  for s in parts[1:])]


def location_matches(label, value):
    """Same city, and every other part of the saved location (state, country) appears in the option."""
    wanted, location = _location_parts(value), _location_parts(label)
    return bool(wanted and location) and location[0] == wanted[0] and set(wanted[1:]) <= set(location[1:])


def select_autocomplete_location(page, control, value):
    """Ashby-style location typeahead: type the city, pick the unique option for the saved place."""
    city = value.partition(',')[0].strip()
    if not city:
        raise ValueError('A city is required for the employer location search.')
    for _ in range(2):
        control.click(timeout=5000)
        control.fill('', timeout=5000)
        control.press_sequentially(city, delay=35)
        deadline = monotonic() + 5
        while monotonic() < deadline:
            options = page.get_by_role('option')
            labels = [t.strip() for t in options.all_inner_texts()]
            hits = [t for t in labels if location_matches(t, value)]
            if len(hits) == 1:
                option = page.get_by_role('option', name=hits[0], exact=True)
                if option.count() != 1 or option.evaluate("e=>e.type==='submit' && !!e.form"):
                    raise ValueError('Location option would submit the form.')
                option.click(timeout=4000)
                return hits[0]
            page.wait_for_timeout(150)
    raise ValueError('Employer offered no matching location.')


def select_lever_location(page, control, value):
    parts = _location_parts

    city = value.partition(',')[0].strip()
    wanted = parts(value)
    if not wanted:
        raise ValueError('A city is required for the employer location search.')
    block = control.locator('xpath=ancestor::*[contains(concat(" ",normalize-space(@class)," ")," application-field ")][1]')
    menu = block.locator('.dropdown-results')
    options = menu.locator(':scope > :visible')
    for _ in range(2):
        control.fill('')
        control.press_sequentially(city, delay=35)
        deadline = monotonic() + 4
        while monotonic() < deadline:
            for label in options.all_inner_texts():
                location = parts(label)
                if location and location[0] == wanted[0] and set(wanted[1:]) <= set(location[1:]):
                    option = menu.get_by_text(label, exact=True).first
                    if option.evaluate("e=>e.type==='submit'"):
                        raise ValueError('Location option would submit the form.')
                    option.click(timeout=4000)
                    if read_lever_location(control, pin=True) != label:
                        raise ValueError('Employer location selection did not persist.')
                    return label
            page.wait_for_timeout(100)
    raise ValueError('Employer offered no matching location.')


def _read(controls: Locator, kind: str, field=None):
    if kind == 'combobox':
        return controls.evaluate("e=>e.getAttribute('aria-expanded') === 'false' ? e.innerText.trim() : ''")
    if field and ashby_education_part(field) == 'school':
        return controls.evaluate("e=>e.value === e.__careerSelectedSchool ? e.value : ''")
    if field and field.name == 'location' and lever_location(controls):
        return read_lever_location(controls)
    if field and education_list(field):
        return controls.evaluate("""e=>e.closest('.select__control,[class*="-control"]')
            ?.querySelector('.select__single-value')?.textContent?.trim() || ''""")
    if kind in ('radio', 'checkbox', 'choice') or kind.startswith('select-'):
        if kind.startswith('select-'):
            selected = controls.evaluate("e=>Array.from(e.selectedOptions, o=>({key:o.value,label:o.label}))")
        else:
            selected = [o for o in _options(controls, field) if o['checked']]
        if field and greenhouse_guard.survey(field):
            for item in selected:
                labels = [o.label for o in field.options if o.value == item['key']]
                label = item['label'].strip()
                if not item['key'] and label.casefold().rstrip('.…') in ('', 'select', 'choose', 'please select'):
                    continue
                if not item['key'] or labels != [label]:
                    return ['__unverified_survey__']
        return [o['key'] for o in selected]
    if kind == 'file':
        return controls.evaluate("e=>Array.from(e.files, f=>f.name)")
    return controls.evaluate("""e=>{
        const parent=e.closest('.select__control,[class*="-control"]');
        const flag=parent?.querySelector('.select__single-value .iti__flag');
        const region=flag && [...flag.classList].find(c=>/^iti__[a-z]{2}$/.test(c));
        if(region)return new Intl.DisplayNames(['en'],{type:'region'}).of(region.slice(-2).toUpperCase());
        const chips=parent?.querySelectorAll('.select__multi-value__label');
        return chips?.length ? Array.from(chips,n=>n.textContent) :
            parent?.querySelector('.select__single-value')?.textContent || e.value;
    }""")


def equivalent(field, observed, expected):
    if field.type == 'location' and not field.options and isinstance(observed, str) and isinstance(expected, str):
        def place(text):
            parts = _location_parts(text)
            if len(parts) == 2 and parts[1].upper() in US_CODES:
                parts.append('united states')
            return parts
        return bool(observed.strip()) and place(observed) == place(expected)
    if field.type == 'phone' and isinstance(observed, str) and isinstance(expected, str):
        return re.sub(r'[ ()\s.-]', '', observed) == re.sub(r'[ ()\s.-]', '', expected)
    def canonical(value):
        values = value if isinstance(value, list) else [value]
        result = []
        for item in values:
            matches = {o.value for o in field.options if item in (o.value, o.label)}
            result.append(next(iter(matches)) if len(matches) == 1 else item)
        return sorted(result)
    return observed is not None and expected is not None and canonical(observed) == canonical(expected)


def _choices(options: list[dict], kind: str, field: FormField, values: list[str]) -> list[str]:
    selected = []
    for value in values:
        label = next((o.label for o in field.options if o.value == value), value)
        tokens = {value.casefold(), label.casefold()}
        if field.type == 'boolean':
            tokens.add('true' if value == 'Yes' else 'false')
        if kind == 'checkbox' and field.type == 'boolean' and len(options) == 1:
            return [options[0]['key']] if value == 'Yes' else []
        matches = [o for o in options if o['key'].casefold() in tokens or o['label'].casefold() in tokens]
        if len(matches) != 1:
            raise ValueError('Answer does not match exactly one displayed option.')
        if eligibility_question(field) and normalize(matches[0]['label']) != normalize(label):
            raise ValueError('Employer eligibility options changed since review.')
        selected.append(matches[0]['key'])
    return selected


def _upload(page: Page, control: Locator, field: FormField, path: Path, expected_sha: str | None,
            *, greenhouse_role: str | None = None) -> list[str]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 5_000_000:
        raise ValueError('Selected attachment is unavailable.')
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if expected_sha and digest != expected_sha:
        raise ValueError('Selected attachment changed before upload.')
    mime = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
    accept = control.get_attribute('accept') or field.accept
    if accept and not any(t.strip().lower() in (path.suffix.lower(), mime, mime.split('/')[0]+'/*', '*/*')
                          for t in accept.split(',')):
        raise ValueError('Employer file input does not accept this attachment type.')
    # Some widgets clear FileList after upload. Pin the new filename element to
    # this upload in this tab. An existing filename or a replaced chip is insufficient.
    hosted_widget = control.evaluate("e=>!!e.closest('.file-upload[data-allow-s3]')")
    if hosted_widget:
        # The form exists in server-rendered HTML before React installs its per-field uploaders.
        page.wait_for_function("""()=>performance.getEntriesByType('resource').some(r=>
            new URL(r.name).pathname.endsWith('/uncacheable_attributes/presigned_fields') && r.responseEnd>0)""",
            timeout=18000)
    control.evaluate(r"""(input, proof)=>{
        const group=input.closest('.ashby-application-form-field-entry,.application-question,[role=group],.file-upload')
            ||input.parentElement;
        const chip=()=>[...group.querySelectorAll(proof.hosted ? '.file-upload__filename,.file-upload__filename *' : '.file-upload__filename,.filename,span,a')]
            .find(e=>e.isConnected && e.getClientRects().length && e.textContent.trim()===proof.name);
        const visible=selector=>[...group.querySelectorAll(selector)].some(e=>e.getClientRects().length);
        const error=()=>visible('.helper-text--error,[id$="-error"]:not(:empty),[role=alert]:not(:empty),.upload-label--error');
        const busy=()=>visible('[role=progressbar]');
        const slot=/(?:^|\[|job_application_)(resume|cover_letter)\]?(?:\[\])?$/;
        const wrongSlot=()=>proof.role && [input.id,input.name].some(key=>{
            const role=key.match(slot)?.[1];
            return role && role!==proof.role;
        });
        if(wrongSlot())throw Error('Attachment does not match the Greenhouse upload slot.');
        const state={...proof,input,group,chip,error,busy,wrongSlot,previous:chip(),changes:0};
        (window.__careerAttachments ??= new Map()).set(proof.id,state);
        group.addEventListener('change',e=>{
            if(e.target===input)state.file=input.files[0];
            if(e.target.type==='file' && (!proof.role || e.target===input))state.changes++;
        },true);
    }""", {'id':field.id, 'name':path.name, 'sha256':digest, 'hosted':hosted_widget,
           'role':greenhouse_role})
    control.set_input_files({'name':path.name, 'mimeType':mime, 'buffer':data}, timeout=5000)
    page.wait_for_function("""id=>{
        const s=window.__careerAttachments.get(id), node=s.chip();
        if(node && !s.previous && s.changes===1)s.receipt=node;
        if(s.hosted)return s.error() || (!!s.receipt && !s.busy());
        return !!s.receipt || [...s.group.querySelectorAll('input[type=file]')].some(
            e=>e.files.length===1 && e.files[0].name===s.name);
    }""", arg=field.id, timeout=20000, polling=100)
    if hosted_widget and not _receipt(page, field):
        raise ValueError('The employer upload widget did not confirm the attachment.')
    return [path.name]


def _receipt(page: Page, field: FormField) -> dict | None:
    return page.evaluate("""id=>{
        const s=window.__careerAttachments?.get(id);
        if(!s || s.previous || s.changes!==1 || !s.group.isConnected || s.error() || s.busy())return null;
        const chip=s.chip();
        if(!chip || (s.receipt && chip!==s.receipt))return null;
        s.receipt=chip;
        return {name:s.name,sha256:s.sha256};
    }""", field.id)


def _set(page: Page, controls: Locator, kind: str, field: FormField, value: str | list[str]):
    values = value if isinstance(value, list) else [value]
    if field.options and eligibility_question(field):
        for v in values:
            labels = [normalize(o.label) for o in field.options if o.value == v]
            if len(labels) != 1:
                raise ValueError('Eligibility answer does not identify exactly one option.')
            if kind.startswith('select-'):
                displayed = controls.evaluate('(e,v)=>[...e.options].filter(o=>o.value===v).map(o=>o.label)', v)
                if [normalize(text) for text in displayed] != labels:
                    raise ValueError('Employer eligibility options changed since review.')
    if kind == 'text' and ashby_education_part(field) == 'school' and isinstance(value, str):
        expected = select_ashby_school(page, controls, value)
    elif kind in ('radio', 'choice', 'checkbox') and field.type in ('boolean', 'single_select', 'multi_select'):
        options = _options(controls, field)
        expected = _choices(options, kind, field, values)
        for item, option in zip(controls.all(), options, strict=True):
            token = option['key']
            if kind in ('checkbox', 'radio') and option['styled']:
                if (kind == 'checkbox' or token in expected) and option['checked'] != (token in expected):
                    item.evaluate("e=>{if(e.matches('input[type=radio],input[type=checkbox]')) e.click()}")
            elif kind == 'checkbox':
                item.set_checked(token in expected, timeout=5000)
            elif token in expected:
                if kind == 'choice':
                    # A <button> defaults to type=submit, but only a form owner can be submitted.
                    if item.evaluate("e=>e.type==='submit' && !!e.form"):
                        raise ValueError('Option would submit the form.')
                    if item.get_attribute('aria-pressed') != 'true':
                        item.click(timeout=5000)
                else:
                    item.check(timeout=5000)
    elif kind.startswith('select-'):
        expected = values
        controls.select_option(value=values, timeout=5000)
    elif education_list(field) and controls.get_attribute('role') == 'combobox':
        expected = select_education(page, controls, values[0])
    elif (field.type == 'location' and not field.options and isinstance(value, str)
          and controls.get_attribute('role') == 'combobox' and controls.is_editable()):
        expected = select_autocomplete_location(page, controls, value)
    elif controls.get_attribute('role') == 'combobox' or controls.get_attribute('aria-haspopup') == 'listbox':
        labels = [next((o.label for o in field.options if o.value == v), v) for v in values]
        expected = labels if field.type == 'multi_select' else labels[0]
        for label in labels:
            if field.raw_type == 'combobox' and controls.get_attribute('data-career-field'):
                if controls.get_attribute('aria-expanded') != 'true':
                    controls.press('Alt+ArrowDown')
            else:
                controls.click(timeout=5000)
            if kind != 'combobox' and controls.is_editable():
                controls.fill(label, timeout=5000)
            controlled = controls.get_attribute('aria-controls')
            if kind == 'combobox' and not controlled:
                controlled = controls.get_attribute('aria-owns')
                if not controlled:
                    raise ValueError('The dropdown lost its list of choices.')
            scope = page.locator(_attr('id', controlled)) if controlled else page
            option_label = re.compile(r'^' + re.escape(label) + r'\s*\+\d+$') if field.raw_type == 'phone_country' else label
            option = scope.get_by_role('option', name=option_label, exact=True)
            option.wait_for(state='visible', timeout=5000)
            if option.evaluate("e=>e.type==='submit'"):
                raise ValueError('Dropdown option would submit the form.')
            option.click(timeout=5000)
    elif kind in ('text', 'textarea', 'email', 'tel', 'number', 'date', 'url', 'search') and isinstance(value, str):
        if field.type in ('single_select','multi_select','file','boolean'):
            raise ValueError('Control type differs from the schema.')
        if field.name == 'location' and lever_location(controls):
            expected = select_lever_location(page, controls, value)
        else:
            expected = value
            # Ashby's text picker treats ISO dates as UTC midnight, shifting the
            # displayed day in western time zones. Native date inputs need ISO.
            if (kind == 'text' and field.type == 'date' and field.raw_type == 'Date'
                    and controls.get_attribute('placeholder') == 'Pick date...'
                    and controls.evaluate("() => Intl.DateTimeFormat().resolvedOptions().locale") == 'en-US'):
                expected = date.fromisoformat(value).strftime('%m/%d/%Y')
            controls.fill(expected, timeout=5000)
    else:
        raise ValueError('Unsupported selector or control type.')
    observed = _read(controls, kind, field)
    if field.type == 'location' and controls.get_attribute('role') == 'combobox':
        # React can briefly show only the typed city after the option click.
        deadline = monotonic() + 2
        while not equivalent(field, observed, expected) and monotonic() < deadline:
            page.wait_for_timeout(50)
            observed = _read(controls, kind, field)
    if not equivalent(field, observed, expected):
        raise ValueError('Filled value did not persist.')
    # Greenhouse marks each input in a required checkbox group as required.
    # Only valueMissing on an unselected option is represented by the group's choice.
    greenhouse_group = kind == 'checkbox' and field.raw_type == 'multi_value_multi_select' and bool(expected)
    if controls.evaluate_all("""(els,group)=>els.some(e=>e.willValidate && !e.validity.valid &&
            !(group && e.validity.valueMissing && !e.validity.customError))""", greenhouse_group):
        raise ValueError('Employer control rejected the supplied value.')
    return observed


def wait_for_greenhouse_controls(page: Page):
    """The server renders inputs before the phone formatter and dropdowns are interactive."""
    phone = page.locator('#application-form.application--form input#phone[type=tel]')
    if phone.count():
        try:
            phone.and_(page.locator('[data-intl-tel-input-id]')).wait_for(state='attached', timeout=4000)
        except PlaywrightTimeout:
            # Some boards use a plain telephone input. Normal readback still applies.
            pass


def fill_fields(page: Page, form: ApplicationForm, draft: Draft, files: dict[str, Path],
                *, file_hashes: dict[str, str] | None = None, alternate_text: set[str] | None = None,
                allow_private_eeo: bool = False, wizard_next=None) -> dict:
    if page.url.split('#')[0] != form.browser_url:
        raise ValueError('Active tab differs from the application URL.')
    if form.ats == 'oracle' and wizard_next is not None:
        wizard_next.evaluate("""button => document.addEventListener('submit', event => {
            event.preventDefault();
            if (event.submitter !== button || !/^next$/i.test(button.innerText.trim())
                || button.getAttribute('aria-label') !== 'Next') event.stopImmediatePropagation();
        }, {capture:true, once:true})""")
    else:
        page.evaluate('() => {' + SUBMIT_GUARD + '}')
    if form.ats == 'greenhouse':
        wait_for_greenhouse_controls(page)
    filled: set[str] = set()
    verified_values = {}
    failures = {}
    handoffs = []
    attached_groups = set()
    unused_alternatives = []
    for field in sorted(form.fields, key=lambda f: (not f.file_upload, f.raw_type != 'phone_country')):
        answer = draft.answers[field.id]
        guarded = form.ats == 'greenhouse' and greenhouse_guard.survey(field)
        value = answer.value
        if field.type in ('hidden', 'unsupported') or (value is None and not guarded):
            continue
        if guarded:
            value = greenhouse_guard.survey_value(field, answer, allow_private_eeo=allow_private_eeo)
        elif field.survey and answer.source != 'job_answer':
            offered_decline = answer.source == 'survey decline' and value == pronouns_decline_text(field)
            private_eeo = (allow_private_eeo and answer.source == 'profile.eeo.hispanic_or_latino'
                           and required_hispanic_disclosure(field))
            reviewed = allow_private_eeo and form.ats == 'ashby' and answer.source in ('review draft', 'standing rule')
            if not (offered_decline or private_eeo or reviewed):
                continue
        try:
            # Greenhouse pairs a letter upload with an optional, often unmounted
            # manual-paste control. The PDF already supplies this exact letter.
            redundant = field.id in (alternate_text or ()) and field.alternative_group in attached_groups
            inactive_follow_up = not field.required and answer.source == 'derived follow-up'
            try:
                controls = _controls(page, form, field)
            except SelectorMissing:
                if redundant or inactive_follow_up:
                    unused_alternatives.append(field.id)
                    continue
                raise
            if (redundant or inactive_follow_up) and not controls.first.is_visible():
                unused_alternatives.append(field.id)
                continue
            kind = _kind(controls)
            if value is None:
                raw = _read(controls, kind, field)
                if any(raw if isinstance(raw, list) else [raw]):
                    raise ValueError('Unapproved survey answer is already selected.')
                continue
            if field.file_upload and kind == 'file' and isinstance(value, str):
                greenhouse = form.ats == 'greenhouse'
                if greenhouse and not greenhouse_guard.attachment_slot(field, value):
                    raise ValueError('Attachment does not match the Greenhouse upload slot.')
                verified_values[field.id] = _upload(page, controls, field, files[value], (file_hashes or {}).get(value),
                                                    greenhouse_role=value if greenhouse else None)
                if field.alternative_group and value == 'cover_letter':
                    attached_groups.add(field.alternative_group)
            else:
                verified_values[field.id] = _set(page, controls, kind, field, value)
            filled.add(field.id)
        except (ValueError, PlaywrightError) as exc:
            failures[field.id] = str(exc).split('\n')[0]
            if field.required and isinstance(exc, SelectorMissing):
                handoffs.append(field.id)
    return {'filled_fields': sorted(filled), 'verified_values': verified_values, 'failures': failures, 'selector_handoffs': handoffs,
            'unused_alternatives': unused_alternatives,
            'missing_required': [sorted(g) for g in required_groups(form.fields) if not g & filled],
            **coverage(form.fields, filled), 'submitted': False}


def readback(page: Page, form: ApplicationForm) -> list[dict]:
    """Capture stable control identity, selected values and actual attached file bytes for approval."""
    fields: list[dict] = []
    for f in form.fields:
        if f.type == 'hidden':
            continue
        proof = None
        receipt = _receipt(page, f) if f.file_upload else None
        try:
            controls = _controls(page, form, f)
            kind = _kind(controls)
            if kind == 'file' and not receipt:
                raw = controls.evaluate("""e=>e.closest('.file-upload[data-allow-s3]')
                    ? [] : Array.from(e.files, f=>f.name)""")
            else:
                raw = _read(controls, kind, f)
        except SelectorMissing:
            if not receipt:
                continue
            kind, raw = 'file', []
        if kind == 'file':
            if raw:
                proof = controls.evaluate("""async e=>{const bytes=await e.files[0].arrayBuffer();
                    return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),
                        b=>b.toString(16).padStart(2,'0')).join('')}""")
            elif receipt:
                raw, proof = [receipt['name']], receipt['sha256']
        labels = {o.value: o.label for o in f.options}
        display = ', '.join(labels.get(v, v) or "" for v in raw) if isinstance(raw, list) else raw
        fields.append(dict(index=len(fields), id=f.id, name=f.name, label=f.label or f.id, type=f.type,
                           required=f.required, raw_value=raw, value=display, sha256=proof))
    if form.ats == 'greenhouse' and any(f.file_upload for f in form.fields):
        if not greenhouse_guard.attachments_match(page, fields):
            for row in fields:
                if row['type'] == 'file':
                    row['sha256'] = None
    return fields


def has_invalid_controls(page, form, verified_values):
    groups = {field.name: {'options': [option.value for option in field.options],
                           'selected': verified_values[field.id]}
              for field in form.fields
              if form.ats == 'greenhouse' and field.raw_type == 'multi_value_multi_select'
              and isinstance(verified_values.get(field.id), list) and verified_values[field.id]}
    return page.evaluate("""groups => [...document.querySelectorAll('input,select,textarea')].some(e => {
        if (!e.willValidate || e.validity.valid) return false;
        if (e.type !== 'checkbox' || !e.form || !e.validity.valueMissing || e.validity.customError ||
            !Object.hasOwn(groups, e.name)) return true;
        const group = groups[e.name];
        if (!group.options.includes(e.value)) return true;
        const selected = [...e.form.elements].filter(c => c.type === 'checkbox' &&
            c.name === e.name && c.checked).map(c => c.value).sort();
        return JSON.stringify(selected) !== JSON.stringify([...group.selected].sort());
    })""", groups)

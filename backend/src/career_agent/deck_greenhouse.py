"""Supplement Greenhouse's public API with controls on its server-rendered application form."""
import re
import httpx
import phonenumbers

from .ats_drafting import Answer
from .ats_education import main_label
from .ats_forms import read_form
from .ats_lever import FormHTML
from .ats_schema import GREENHOUSE_DEMOGRAPHIC_CONSENT, FormField, Option, uses_dom
from .profile_projection import country_name
from .deck_profile_answers import education_dates, education_month, estimated_enrollment


def hidden(node):
    return ('disabled' in node.attrib or 'hidden' in node.attrib or node.get('aria-hidden') == 'true'
            or node.get('type') in ('hidden','submit','button','reset')
            or re.search(r'(?:display:\s*none|visibility:\s*hidden)', node.get('style',''), re.I))


def checkbox_parent(fields):
    """Match a hosted checkbox to its public multi-select by both ID and option label."""
    options = {f'{field.id}_{option.value}': option.label.strip()
               for field in fields if field.type == 'multi_select' and field.id.endswith('[]')
               for option in field.options}
    return options


def normalize_hosted_form(form):
    """Bind hosted selectors while retaining public field identities."""
    if form.ats != 'greenhouse':
        return form
    months = [f for f in form.fields if f.section == 'Employer form' and re.fullmatch(r'(?:start|end)-month--\d+', f.id)]
    if months:
        form = form.model_copy(update={'fields': [
            f.model_copy(update={'section': 'Education'}) if f in months else f for f in form.fields]})
    options = checkbox_parent(form.fields)
    fields = [f for f in form.fields if not (
        f.type == 'unsupported' and f.raw_type == 'checkbox' and f.id == f.control_id
        and options.get(f.id) == f.label.strip())]
    city_picker = next((f for f in fields if f.id == f.control_id == 'candidate-location'
                        and f.section == 'Employer form' and f.raw_type == 'combobox'), None)
    location = next((f for f in fields if f.id == f.name == 'location' and f.type == 'location'
                     and f.section == 'location_questions' and not f.control_id), None)
    if city_picker and location:
        bound = location.model_copy(update={'control_id': city_picker.control_id,
                                            'required': location.required or city_picker.required})
        fields = [bound if f is location else f for f in fields if f is not city_picker]
    return form.model_copy(update={'fields': fields}) if fields != form.fields else form


def supplement(form, markup):
    dom = FormHTML()
    dom.feed(markup)
    dom.close()
    if form.greenhouse_embedded and not any(node.get('id') == 'application-form' for node in dom.root.iter('form')):
        raise ValueError('Greenhouse embedded application form is unavailable.')
    labels = {n.get('for'): ''.join(n.itertext()).strip() for n in dom.root.iter('label')}
    controls = {n.get('id'): n for n in dom.root.iter() if n.tag in ('input','select','textarea')
                and n.get('id') and dom.closest(n, hidden) is None}
    elements = {n.get('id'): n for n in dom.root.iter() if n.get('id')}

    def hints(node):
        description = ' '.join(''.join(elements[key].itertext()).strip()
                               for key in node.get('aria-describedby', '').split() if key in elements)
        return dict(description=description, placeholder=node.get('placeholder', ''))

    known = {name for f in form.fields for name in (f.id, f.name, f.control_id, f.id.removesuffix('[]')) if name}
    fields = []
    for field in form.fields:
        node = next((controls[key] for key in (field.control_id, field.id, field.name) if key in controls), None)
        if field.name == GREENHOUSE_DEMOGRAPHIC_CONSENT and node is None:
            # The public API omits the hosted flag that enables a separate checkbox.
            flags = re.findall(r'"demographic_data_consent_applies"\s*:\s*true\s*,\s*'
                               r'"single_purpose_consent"\s*:\s*(true|false)\b', markup)
            if flags == ['false']:
                continue
        if node is not None:
            details = hints(node)
            field = field.model_copy(update={key: value for key, value in details.items()
                                            if value and not getattr(field, key)})
        fields.append(field)
    for key, node in controls.items():
        tag, attrs = node.tag, node.attrib
        required = attrs.get('aria-required') == 'true' or 'required' in attrs
        education = re.fullmatch(r'(?:school|degree|discipline|(?:start|end)-(?:month|year))--\d+', key)
        city_picker = key == 'candidate-location' and attrs.get('role') == 'combobox' and 'location' in known
        if key in known or not (required or education or city_picker or key == 'country'):
            continue
        raw = attrs.get('role') or attrs.get('type') or tag
        kind = {'input':'text','text':'text','number':'number','combobox':'text','textarea':'textarea',
                'select':'single_select','date':'date','email':'email','tel':'phone','url':'url'}.get(raw,'unsupported')
        phone_country = key == 'country' and raw == 'combobox' and 'phone' in controls
        label = (labels.get(key) or attrs.get('aria-label') or key).strip().rstrip('*').strip()
        options = [Option(value=o.get('value',''.join(o.itertext())), label=''.join(o.itertext()).strip())
                   for o in node.iter('option') if o.get('value') != '']
        fields.append(FormField(id=key,name=key,control_id=key,required=required,type=kind,
                                raw_type='phone_country' if phone_country else raw,
                                label='Phone country' if phone_country else label,
                                options=options, section='Education' if education else 'Employer form', **hints(node)))
    flags = ['The employer uses reCAPTCHA. Verification may be required at submission.'] if re.search(
        r'grecaptcha-badge|recaptcha(?:\.net|/enterprise\.js|/api\.js)', markup, re.I) else []
    return normalize_hosted_form(form.model_copy(update={'fields':fields, 'risk_flags':flags}))


def read_deck_form(posting, *, transport=None):
    if uses_dom(posting.ats):
        from .generic_application import read_application
        from .account_gate import prepare
        if gate := prepare(posting):
            return gate
        try:
            return read_application(posting)
        except ValueError as exc:
            if 'sign in or enter a code' in str(exc) and (gate := prepare(posting, login_detected=True)):
                return gate
            raise
    form = read_form(posting, transport=transport)
    if posting.ats == 'greenhouse':
        with httpx.Client(transport=transport, timeout=15, follow_redirects=False) as client:
            response = client.get(posting.apply_url)
            if response.has_redirect_location:
                response = client.get(posting.greenhouse_embed_url)
                form.greenhouse_embedded = True
        form = supplement(form, response.raise_for_status().text)
    return form


def hosted_answer(field, profile, facts):
    if field.raw_type == 'phone_country':
        country = profile.get('phone_country') or profile.get('country')
        if not country and profile.get('work_authorization', {}).get('United States') is True:
            try:
                number = phonenumbers.parse(profile.get('phone') or '', 'US')
                if phonenumbers.is_valid_number_for_region(number, 'US'):
                    country = 'United States'
            except phonenumbers.NumberParseException:
                pass
        return Answer(value=country_name(country) if country else None, source='standard answer' if country else '',
                      needs_review=not country, reason='Phone country from profile.' if country else 'Choose phone country.')
    missing = Answer(reason='Enter the school record as listed by the employer.')
    if not field.id.endswith('--0'):
        return missing
    schools = {}
    for fact in facts:
        key = fact.get('key','').split('.')
        if len(key) == 3 and key[0] == 'education':
            schools.setdefault(key[1], {}).setdefault(key[2], []).append(fact)
    if not schools:
        return missing
    if len(schools) == 1:
        school = next(iter(schools.values()))
    else:
        # Do not join the school from one record to the degree or dates of another.
        dated = []
        for record in schools.values():
            dates = record.get('dates', [])
            years = re.findall(r'\b(?:19|20)\d\d\b', str(dates[0]['value'])) if len(dates) == 1 else []
            if not years:
                return missing
            dated.append((max(years), record))
        newest_year = max(y for y, _ in dated)
        latest = [record for year, record in dated if year == newest_year]
        if len(latest) != 1:
            return missing
        school = latest[0]
    key = field.id.split('--')[0]
    prop = 'dates' if key in ('start-year', 'end-year', 'start-month', 'end-month') else key
    if prop == 'discipline' and prop not in school:
        prop = 'degree'
    evidence = school.get(prop, [])
    if len(evidence) != 1 or not isinstance(value := evidence[0]['value'], str):
        return missing
    if key in ('start-month', 'start-year') and len(degrees := school.get('degree', [])) == 1:
        if start := estimated_enrollment(value.strip(), degrees[0]['value']):
            return Answer(value=start.strftime('%B' if key == 'start-month' else '%Y'),
                          source='profile.education', needs_review=True, evidence=evidence + degrees,
                          reason='Estimated from degree and graduation date.')
    if key == 'school':
        value = value.partition('|')[0].strip()
    if key == 'degree':
        degrees = [(r'bachelor|b\.?[as]\b|bsc\b', "Bachelor's Degree"),
                   (r'master of business administration|mba\b','Master of Business Administration (M.B.A.)'),
                   (r'master|m\.?[as]\b|msc\b', "Master's Degree"), (r'associate', "Associate's Degree"),
                   (r'ph\.?d|doctor of philosophy', 'Doctor of Philosophy (Ph.D.)')]
        value = next((label for pattern, label in degrees if re.match(pattern, value, re.I)), value)
    elif key == 'discipline' and prop == 'degree':
        match = re.search(r'\bin\s+(.+)$', value, re.I)
        value = match[1] if match else ''
    elif key.endswith('-month'):
        dates = education_dates(value)
        if key == 'start-month' and len(dates) != 2:
            return missing
        month = education_month(dates[0] if key == 'start-month' else dates[-1])
        value = month.strftime('%B') if month else ''
    elif prop == 'dates':
        years = re.findall(r'\b(?:19|20)\d\d\b', value)
        if len(years) == 2:
            value = years[0] if key == 'start-year' else years[1]
        elif len(years) == 1 and key == 'end-year' and re.fullmatch(r'[A-Za-z]+\.? (?:19|20)\d{2}', value.strip()):
            value = years[0]
        else:
            value = ''
    if key == 'discipline':
        value = main_label(value)
    return (Answer(value=value, source='profile.education', reason='Imported education record. Match the employer option.',
                   evidence=evidence, needs_review=False) if value else missing)

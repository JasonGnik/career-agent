"""Cook County's signed-in, external Taleo wizard."""
import json
from datetime import datetime
import re
from urllib.parse import urlsplit

from playwright.sync_api import TimeoutError

from .answer_rules import category
from .application_judgment import normalize
from .ats_drafting import Answer
from .ats_schema import FormField
from .deck_answers import remembered_choice
from .gate_taleo import FLOW, HOST, MASS, same_job
from .deck_choices import CHOICE_PROPOSAL
from .profile_import import STATE_ABBREVIATIONS
from .review_drafts import unverified_qualification

PERSONAL = 'Candidate Personal Information'
ADDITIONAL = 'Additional Information'
QUALIFICATIONS = 'Qualifications'
STEPS = {PERSONAL: 2, ADDITIONAL: 3, QUALIFICATIONS: 4}
MASS_PERSONAL = 'Personal Information'
MASS_STEPS = {MASS_PERSONAL: 2, 'General Questions': 3, 'Job Specific Questions': 4, 'Education': 5,
              'Employment History': 6, 'Licenses and Certifications': 7}
NEXT = 'et-ef-content-ftf-saveContinueCmd'
FORM = 'form#et-ef'

# Taleo hides "Required" inside labels and uses a numbered legend for radio groups.
# Option IDs are internal Java class names. Bind to unique visible labels instead.
READ = r"""form => {
  const shown = e => e.getClientRects().length && !e.disabled;
  const controls = [...form.elements].filter(e => shown(e) &&
      e.matches('input:not([type=hidden],[type=button],[type=submit]),select,textarea'));
  const rows = [];
  for (const el of controls) {
    const radio = el.type === 'radio';
    const group = radio ? controls.filter(x=>x.name === el.name && x.type === 'radio') : [];
    if (radio && el !== group[0]) continue;
    const label = x => x.labels?.[0]?.innerText.trim();
    const prompt = (radio ? el.closest('fieldset')?.querySelector('legend')?.innerText :
        label(el)) || '';
    const options = radio ? group.map(label) : [...(el.options || [])]
        .filter(o=>!o.disabled && o.value).map(o=>o.label.trim());
    const value = radio ? group.find(x=>x.checked) : el;
    rows.push({
      id:radio ? el.name : el.id, name:el.name, raw_type:el.type,
      label:prompt.replace(/\s+/g,' ').replace(/^\d+\.\s*/, '').replace(/\s*\.?\s*Required\s*$/, '').trim(),
      required:el.required || /\bRequired\b/.test(prompt),
      options:options.filter(x=>x && !/^(?:Not Specified|Select One\.\.\.)$/.test(x)).map(x=>({value:x,label:x})),
      actual:radio ? (value && label(value)) : el.type==='checkbox' ? (el.checked?'Yes':'No') :
          el.options ? el.selectedOptions[0]?.label.trim() : el.value
    });
  }
  return rows;
}"""


def _check(flow, title):
    page = flow.page
    flow.challenge()
    url = urlsplit(page.url)
    mass = url.netloc == MASS
    number = (MASS_STEPS if mass else STEPS).get(title)
    status = page.locator('span.flowstatus').all_inner_texts()[:1]
    if (url.scheme != 'https' or url.netloc != flow.posting.host or url.netloc not in (HOST, MASS)
            or not number or (url.path != FLOW and not same_job(page.url, flow.posting))
            or page.title() != title or page.locator(FORM).count() != 1
            or (status != [f'Step {number} out of 11'] and not (mass and status == [f'Step {number - 1} out of 10']))):
        flow.stop('Taleo changed the application step. Review the employer page before continuing.')


def _select(flow, suffix, label):
    if not label:
        flow.stop('Check the country, state and city in your profile for Taleo.')
    element = flow.page.locator(f'{FORM} select[id$="{suffix}"]')
    try:
        element.locator('option').filter(has_text=re.compile(r'^\s*' + re.escape(label) + r'\s*$')).first.wait_for(
            state='attached', timeout=5000)
        if element.evaluate('(e,v)=>[...e.options].filter(o=>o.label.trim()===v&&!o.disabled).length', label) != 1:
            flow.stop('Taleo did not offer a unique match for your location or recruiting source.')
        if element.evaluate('e=>e.selectedOptions[0]?.label.trim()') != label:
            element.select_option(label=label, timeout=3000)
    except TimeoutError:
        flow.challenge()
        flow.stop('Taleo did not offer a matching location or recruiting source. Check the employer page.')


def _personal(flow):
    profile, page = flow.profile, flow.page
    alerts = page.locator(f'{FORM} input[type=checkbox][id$=sendMeJobs]')
    if alerts.count() != 1 or alerts.is_checked():
        flow.stop('Review the job alert setting before saving personal information.')
    state = profile.get('state')
    state = next((name for name, code in STATE_ABBREVIATIONS.items() if state == code), state)
    mass = flow.posting.host == MASS
    choices = {
        '_CWMA_STATE': (state, 'state'),
        '_PreferredPhone': ('Cellular Phone', 'phone'),
        '-recruitmentSourceType': ('Our Web Site', ''),
        'recruitmentSourceDP': ('Career Section', ''),
    } if mass else {
        '_ResidenceLocation-0': (profile.get('country'), 'country'),
        '_ResidenceLocation-1': (state, 'state'),
        '_ResidenceLocation-2': (profile.get('city'), 'city'),
        '_PreferredPhone': ('Cellular Phone', 'phone'),
        '-recruitmentSourceType': ('Job Posting Websites', ''),
        'recruitmentSourceDP': ('Internet Job Board', ''),
    }
    for suffix, (label, _) in choices.items():
        _select(flow, suffix, label)
    gender = flow.disclosures.get('gender', '').casefold()
    salutation = {'male': 'Mr.', 'man': 'Mr.', 'female': 'Ms.', 'woman': 'Ms.'}.get(gender)
    phone = re.sub(r'\D', '', profile.get('phone') or '')
    if len(phone) == 11 and phone.startswith('1'):
        phone = phone[1:]
    if len(phone) != 10:
        phone = None
    elif mass:
        phone = f'{phone[:3]}-{phone[3:6]}-{phone[6:]}'
    return {
        **choices,
        **({} if mass else {'_mbPrefix': (profile.get('prefix') or salutation, 'eeo.gender')}),
        '_personal_info_FirstName': (profile.get('first_name'), 'first_name'),
        '_personal_info_LastName': (profile.get('last_name'), 'last_name'),
        '_personal_info_Address': (profile.get('street_address'), 'street_address'),
        '_personal_info_City': (profile.get('city'), 'city'),
        '_personal_info_ZipCode': (profile.get('postal_code'), 'postal_code'),
        '_personal_info_MobilePhone': (phone, 'phone'),
        '_personal_info_EmailAddress': (profile.get('email'), 'email'),
    }


def _questions(flow, title, known):
    fields, proposed = [], {}
    for row in flow.page.locator(FORM).evaluate(READ):
        match = next((v for k, v in known.items() if row['id'].endswith(k)), None)
        if not match and not row['required'] and title in (PERSONAL, MASS_PERSONAL, 'Employment History'):
            continue
        radio = row['raw_type'] in ('radio', 'select-one')
        if (not row['label'] or not row['id'] or not row['name']
                or radio and (not row['options'] or len({o['label'] for o in row['options']}) != len(row['options']))
                or not radio and row['raw_type'] not in ('text', 'email', 'tel', 'textarea', 'checkbox')):
            flow.stop('Taleo has an unfamiliar question. Check the employer page before continuing.')
        row.pop('actual', None)
        row['required'] = bool(match) or row['required']
        kind = {'checkbox': 'boolean', 'textarea': 'textarea'}.get(row['raw_type'], 'text')
        field = FormField(**row, section=title, type='single_select' if radio else kind)
        fields.append(field)
        if match:
            value, key = match
            review = key in ('', 'eeo.gender')
            if radio and value not in {o.label for o in field.options}:
                value = None
            proposed[field.id] = Answer(
                value=value, source='profile.' + key if key else 'review draft',
                needs_review=review or not value,
                reason=('Check your preferred title.' if key == 'eeo.gender' else
                        'Check where you found this job.' if not key else 'From your profile.')).model_dump()
    if len(proposed) != len(known):
        flow.stop('Taleo changed the personal information form. Check the employer page.')
    return fields, proposed


def _qualification(field, answer, profile, facts=None):
    """Retain unsupported experience drafts only when the candidate opted in."""
    source = answer['source']
    if source in ('job_answer', 'answer memory', 'saved_answer', 'confirmed_equivalent', 'profile.response'):
        return answer
    question = normalize(field.label).rstrip('?.')
    facts = facts or {}
    interview = facts.get('interview', {})
    if (field.section == 'Job Specific Questions'
            and question == 'based on your education and/or experience, which of the following requirements do you meet'
            and interview.get('degree.held') in ('bachelor', 'master', 'doctorate')
            and any('information technology application development and support' in normalize(o.label)
                    for o in field.options)):
        degrees = [r for r in facts.get('education', []) if r['key'].endswith('.degree')
                   and re.search(r'\b(?:bachelor|master|doctorate)\b', r['value'], re.I)
                   and re.search(r'\b(?:computer science|information technology|software engineering|'
                                 r'computer engineering|information systems|informatics|computing)\b', r['value'], re.I)]
        if degrees and (value := remembered_choice(field, 'A Bachelor’s degree or higher in a related field.')):
            return Answer(value=value, source='profile.education', evidence=degrees,
                          reason='Check that your degree is related to application development.').model_dump()
    if field.section == 'General Questions':
        unrestricted = interview.get('work_authorization.status') in ('us_citizen', 'us_permanent_resident')
        prefs = profile.get('answer_preferences', {})
        if (question == 'are you legally authorized to work in the united states of america on an unrestricted basis'
                and unrestricted and profile.get('work_authorization', {}).get('United States') is True
                and profile.get('visa_sponsorship', {}).get('United States') is False):
            return Answer(value=remembered_choice(field, 'Yes'), source='profile.work_authorization.United States',
                          reason='From your unrestricted US work authorization and sponsorship answers.').model_dump()
        family = question.startswith('do you have any immediate family working in massachusetts state government? ')
        previous = question == ('have you had prior employment, in any capacity, with an agency or department '
                                'of the commonwealth of massachusetts')
        if (not answer.get('value') and prefs.get('draft_unverified')
                and ((family and prefs.get('no_conflicts')) or previous)):
            return Answer(value=remembered_choice(field, 'No'), source='review draft',
                          reason='Check your default for family or prior ties to this employer.').model_dump()
    sponsorship = (profile.get('visa_sponsorship') or {}).get('United States')
    if (isinstance(sponsorship, bool) and re.fullmatch(
            r'will you now or in the future require sponsorship for employment visa status'
            r'(?: \(e\.g\., h-1b visa status\))?', question)):
        return Answer(value=remembered_choice(field, 'Yes' if sponsorship else 'No'),
                      source='profile.visa_sponsorship.United States',
                      reason='From your US visa sponsorship answer.').model_dump()
    if (not answer.get('value') and (profile.get('answer_preferences') or {}).get('draft_unverified')
            and question in ('are you currently employed by cook county', 'are you a current cook county employee',
                             'are you currently working as an agency staff contractor, contingent worker, '
                             'intern or extern at cook county health')
            and 'cook county' not in normalize(profile.get('recent_company') or '')):
        return Answer(value=remembered_choice(field, 'No'), source='review draft',
                      reason='Check your default for prior or current ties to this employer.').model_dump()
    if (source in (CHOICE_PROPOSAL, 'model draft', 'eligibility proposal')
            or source in ('review draft', 'experience draft') and not answer.get('evidence')
            and category(field) not in ('prior_employment', 'ties', 'schedule', 'workplace', 'travel')):
        if source == 'review draft' and (proposal := unverified_qualification(field, profile, facts)):
            if answer.get('value') == proposal.value:
                return proposal.model_dump()
        return Answer(reason='Check this qualification against your own experience.').model_dump()
    return answer


def _education(flow):
    from .apply_deck import review_profile
    candidate = review_profile(flow.store, flow.scope)
    facts = candidate[2] if candidate else {}
    rows = facts.get('education', [])
    schools = [r for r in rows if r['key'].endswith('.school')]
    degrees = [r for r in rows if r['key'].endswith('.degree')]
    if (len(schools) != 1 or len(degrees) != 1
            or schools[0]['key'].rsplit('.', 1)[0] != degrees[0]['key'].rsplit('.', 1)[0]
            or facts.get('interview', {}).get('degree.held') != 'bachelor'
            or not re.search(r'\bbachelor\b', degrees[0]['value'], re.I)):
        flow.stop('Check the school, program and completed degree on the MassCareers education page.')
    known = {'_education_StudyLevel': ("Bachelor's Degree", 'education'),
             '_Education_Status': ('Graduated', 'education')}
    controls = flow.page.locator(FORM).evaluate(READ)
    for suffix, fact in [('_education_Institution', schools[0]), ('_education_Program', degrees[0])]:
        current = [row.get('actual') for row in controls if row['id'].endswith(suffix)]
        if (len(current) != 1 or len((current[0] or '').strip()) < 5
                or normalize(current[0]) not in normalize(fact['value'])):
            flow.stop('Check the school and program MassCareers read from your résumé.')
        known[suffix] = (current[0], 'education')
    return known


def _month(value):
    for format in ('%b %Y', '%B %Y', '%Y-%m', '%m/%Y'):
        try:
            return datetime.strptime(value.replace('.', ''), format)
        except ValueError:
            pass


def _employment(flow):
    """Match each parsed row to exactly one confirmed role, including repeated employers."""
    from .apply_deck import review_profile
    candidate = review_profile(flow.store, flow.scope)
    history = {}
    for row in candidate[2].get('rule_rows', []) if candidate else []:
        if row['key'].startswith('experience.') and isinstance(row['value'], str):
            _, role, attr = row['key'].split('.', 2)
            history.setdefault(role, {})[attr] = row['value']
    page = flow.page
    parsed = {r['id']: r.get('actual') for r in page.locator(FORM).evaluate(READ)}
    known, used = {}, set()
    for employer, company in parsed.items():
        if not employer.endswith('_experience_Employer'):
            continue
        prefix = employer.removesuffix('Employer')
        month, year = (parsed.get(prefix + 'BeginDate.' + part, '') for part in ('month', 'year'))
        start = _month(f'{month} {year}')
        matches = [(i, role) for i, role in history.items() if start and _month(role.get('start', '')) == start
                   and (normalize(role.get('company', '')) in normalize(company)
                        or normalize(role.get('title', '')) in normalize(parsed.get(prefix + 'JobFunction', '')))
                   and role.get('company') and role.get('title')]
        if len(matches) != 1 or matches[0][0] in used:
            flow.stop('Check the employer and start date on each MassCareers work history entry.')
        key, role = matches[0]
        used.add(key)
        current = normalize(role.get('end', '')) in ('present', 'current', 'ongoing')
        end = _month(role.get('end', ''))
        if not current and (not end or end < start):
            flow.stop('Check the end date on your MassCareers work history.')
        checkbox = prefix.replace('-frm-dv_', '-frm:dv_') + 'CurrentEmployer'
        if checkbox not in parsed:
            flow.stop('Check the current job setting on your MassCareers work history.')
        page.locator(f'input[id={json.dumps(checkbox)}]').set_checked(current)
        known[checkbox] = ('Yes' if current else 'No', 'experience')
        values = dict(Employer=role['company'], JobFunction=role['title'])
        bullets = [v for k, v in role.items() if k.startswith('bullet.')]
        if bullets:
            values['Responsibility'] = '\n'.join(bullets)
        for name, date in [('BeginDate', start), ('EndDate', end)]:
            if date:
                values[name + '.month'] = date.strftime('%b')
                values[name + '.year'] = date.strftime('%Y')
        known.update({prefix + k: (v, 'experience') for k, v in values.items()})
    if not used or page.locator('input[id$=PermissionToContact]:checked').count():
        flow.stop('Check your work history and supervisor contact permissions on MassCareers.')
    return known


def _fill(flow, title):
    page = flow.page
    known = _personal(flow) if title in (PERSONAL, MASS_PERSONAL) else {}
    if title == 'Education':
        known = _education(flow)
    elif title == 'Employment History':
        known = _employment(flow)
    fields, proposed = _questions(flow, title, known)

    def prepare(values):
        values.update(proposed)
        for field in fields:
            if title in (QUALIFICATIONS, 'General Questions', 'Job Specific Questions') and field.type == 'single_select':
                values[field.id] = _qualification(field, values[field.id], flow.profile, flow.evidence)

    draft = flow.draft(fields, title, prepare=prepare)
    for field in fields:
        value = draft.answers[field.id].value
        if not value:
            continue
        if field.raw_type == 'radio':
            group = page.locator(f'{FORM} input[type=radio][name={json.dumps(field.name)}]')
            group.and_(page.get_by_role('radio', name=value, exact=True)).check(timeout=4000)
        elif field.raw_type == 'checkbox':
            if not field.id.endswith('_experience_CurrentEmployer'):
                flow.stop('Review the employer’s additional checkbox.')
            page.locator(f'input[id={json.dumps(field.id)}]').set_checked(value == 'Yes')
        elif field.raw_type == 'select-one':
            target = page.locator(f'{FORM} select[id={json.dumps(field.id)}]')
            if target.evaluate('e=>e.selectedOptions[0]?.label.trim()') != value:
                target.select_option(label=value, timeout=4000)
        else:
            element = page.locator(f'{FORM} [id={json.dumps(field.id)}]')
            if element.input_value() != value:
                element.fill(value)
    _check(flow, title)
    fresh, _ = _questions(flow, title, known)
    if fields != fresh or page.locator(f'{FORM} :is([id$=sendMeJobs],[id$=PermissionToContact]):checked').count():
        flow.stop('Taleo changed the questions or job alert settings after filling.')
    actual = {row['id']: row.get('actual') for row in page.locator(FORM).evaluate(READ)}
    rows = [dict(id=f.id, label=f.label, value=actual.get(f.id),
                 status='filled' if actual.get(f.id) and actual[f.id] == draft.answers[f.id].value else 'unverified')
            for f in fields]
    flow.report(fields, draft, rows)


def run_steps(flow):
    page = flow.page
    for title in MASS_STEPS if flow.posting.host == MASS else STEPS:
        if page.title() != title:
            continue
        _check(flow, title)
        if title == 'Licenses and Certifications':
            rows = page.locator(FORM).evaluate(READ)
            if (not getattr(flow, 'optional_licenses', False) or not rows
                    or any(r['required'] or '_certification_' not in r['id']
                           or r.get('actual') not in ('', 'Not Specified', 'Month', 'Year') for r in rows)):
                flow.stop('Check the licenses and certifications requested for this job.')
        else:
            _fill(flow, title)
        _check(flow, title)
        button = page.locator(f'{FORM} input[type=button]#{NEXT}')
        if (button.count() != 1 or not button.is_visible() or not button.is_enabled()
                or button.input_value() != 'Save and Continue'
                or f"cmdSubmit('et-ef','{NEXT}'" not in (button.get_attribute('onclick') or '')
                or page.locator(':invalid:visible,[aria-invalid=true]:visible').count()):
            flow.stop('Taleo did not show the expected Save and Continue button or highlighted an invalid field.')
        button.click(timeout=10000)
        page.wait_for_load_state('domcontentloaded', timeout=15000)
        flow.challenge()
    if flow.posting.host == MASS:
        from .taleo_mass import remaining
        return remaining(flow)
    flow.stop('Continue this application in the Taleo portal. Check the remaining questions before submitting.')

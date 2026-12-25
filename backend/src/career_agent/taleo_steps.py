"""Cook County's signed-in, external Taleo wizard."""
import json
import re
from urllib.parse import urlsplit

from playwright.sync_api import TimeoutError

from .answer_rules import category
from .application_judgment import normalize
from .ats_drafting import Answer
from .ats_schema import FormField
from .deck_answers import remembered_choice
from .deck_choices import CHOICE_PROPOSAL
from .profile_import import STATE_ABBREVIATIONS

PERSONAL = 'Candidate Personal Information'
ADDITIONAL = 'Additional Information'
QUALIFICATIONS = 'Qualifications'
STEPS = {PERSONAL: 2, ADDITIONAL: 3, QUALIFICATIONS: 4}
NEXT = 'et-ef-content-ftf-saveContinueCmd'
FORM = 'form#et-ef'
PATHS = {'/careersection/200/jobapply.ftl', '/careersection/careersection/candidateacquisition/flow.jsf'}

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
      actual:radio ? (value && label(value)) : el.options ? el.selectedOptions[0]?.label.trim() : el.value
    });
  }
  return rows;
}"""


def _check(flow, title):
    page = flow.page
    flow.challenge()
    url = urlsplit(page.url)
    if (url.scheme != 'https' or url.netloc != flow.posting.host or url.netloc != 'cookcountyil.taleo.net'
            or url.path not in PATHS or page.title() != title or page.locator(FORM).count() != 1
            or page.locator('span.flowstatus').all_inner_texts()[:1] != [f'Step {STEPS[title]} out of 11']):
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
    choices = {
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
    return {
        **choices,
        '_mbPrefix': (profile.get('prefix') or salutation, 'eeo.gender'),
        '_personal_info_FirstName': (profile.get('first_name'), 'first_name'),
        '_personal_info_LastName': (profile.get('last_name'), 'last_name'),
        '_personal_info_Address': (profile.get('street_address'), 'street_address'),
        '_personal_info_City': (profile.get('city'), 'city'),
        '_personal_info_ZipCode': (profile.get('postal_code'), 'postal_code'),
        '_personal_info_MobilePhone': (phone if len(phone) == 10 else None, 'phone'),
        '_personal_info_EmailAddress': (profile.get('email'), 'email'),
    }


def _questions(flow, title, known):
    fields, proposed = [], {}
    for row in flow.page.locator(FORM).evaluate(READ):
        match = next((v for k, v in known.items() if row['id'].endswith(k)), None)
        if not match and not row['required'] and title == PERSONAL:
            continue
        radio = row['raw_type'] in ('radio', 'select-one')
        if (not row['label'] or not row['id'] or not row['name']
                or radio and (not row['options'] or len({o['label'] for o in row['options']}) != len(row['options']))
                or not radio and row['raw_type'] not in ('text', 'email', 'tel', 'textarea')):
            flow.stop('Taleo has an unfamiliar question. Check the employer page before continuing.')
        row.pop('actual', None)
        row['required'] = bool(match) or row['required']
        field = FormField(**row, section=title, type='single_select' if radio else 'text')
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


def _qualification(field, answer, profile):
    """These questions determine eligibility. A résumé omission is not a negative answer."""
    source = answer['source']
    if source in ('job_answer', 'answer memory', 'saved_answer', 'confirmed_equivalent', 'profile.response'):
        return answer
    question = normalize(field.label).rstrip('?.')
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
        return Answer(reason='Check this qualification against your own experience.').model_dump()
    return answer


def _fill(flow, title):
    page = flow.page
    known = _personal(flow) if title == PERSONAL else {}
    fields, proposed = _questions(flow, title, known)

    def prepare(values):
        values.update(proposed)
        for field in fields:
            if title == QUALIFICATIONS and field.type == 'single_select':
                values[field.id] = _qualification(field, values[field.id], flow.profile)

    draft = flow.draft(fields, title, prepare=prepare)
    for field in fields:
        value = draft.answers[field.id].value
        if not value:
            continue
        if field.raw_type == 'radio':
            group = page.locator(f'{FORM} input[type=radio][name={json.dumps(field.name)}]')
            group.and_(page.get_by_role('radio', name=value, exact=True)).check(timeout=4000)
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
    if fields != fresh or page.locator(f'{FORM} [id$=sendMeJobs]:checked').count():
        flow.stop('Taleo changed the questions or job alert settings after filling.')
    actual = {row['id']: row.get('actual') for row in page.locator(FORM).evaluate(READ)}
    rows = [dict(id=f.id, label=f.label, value=actual.get(f.id),
                 status='filled' if actual.get(f.id) and actual[f.id] == draft.answers[f.id].value else 'unverified')
            for f in fields]
    flow.report(fields, draft, rows)


def run_steps(flow):
    page = flow.page
    for title in STEPS:
        if page.title() != title:
            continue
        _check(flow, title)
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
    flow.stop('Continue this application in the Taleo portal. Check the remaining questions before submitting.')

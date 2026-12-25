"""Read back Oracle's dependent US address controls after identity verification."""
import re

from playwright.sync_api import TimeoutError

from .ats_drafting import Answer
from .ats_schema import FormField


CONTACT = {
    'first_name': ('First Name', 'input[id^=firstName-]'),
    'last_name': ('Last Name', 'input[id^=lastName-]'),
    'email': ('Email Address', 'input[id^=email-]'),
    'phone': ('Phone Number', 'input[type=tel]'),
    'street_address': ('Address1', 'input[id^=addressLine1-]'),
    'city': ('City', 'input[id^=city-]'),
    'state': ('State', 'input[id^=region2-]'),
    'postal_code': ('Postal Code', 'input[id^=postalCode-]'),
    'county': ('County', 'input[id^=region1-]'),
}


def matches(key, actual, expected):
    if not actual or not expected:
        return False
    if key == 'phone':
        return re.sub(r'\D', '', actual) == re.sub(r'\D', '', expected)
    return ' '.join(actual.casefold().split()) == ' '.join(expected.casefold().split())


def choose(flow, key, expected):
    page = flow.page
    label, css = CONTACT[key]
    control = page.locator(css + ':visible')
    if matches(key, control.input_value(), expected):
        return
    if not control.is_editable():
        flow.stop(f'Check the {label} saved on your Oracle account.')
    control.click()
    control.fill('')
    control.press_sequentially(expected, delay=75)
    options = page.locator('[role=option]:visible:not([aria-disabled=true])')
    try:
        options.first.wait_for(timeout=4500)
    except TimeoutError:
        flow.stop(f'Oracle did not offer a matching {label}. Check the saved address.')
    page.wait_for_timeout(500)
    wanted = options.filter(has_text=re.compile(r'^\s*' + re.escape(expected) + r'\s*$', re.I))
    if key == 'postal_code' and wanted.count() == 0:
        # Composite results must confirm all three address components. A
        # partial ZIP or another city in the same ZIP is insufficient.
        wanted = options
        for part in (expected, flow.profile['city'], flow.profile['state']):
            wanted = wanted.filter(has_text=re.compile(r'(?<![\w-])' + re.escape(part) + r'(?![\w-])', re.I))
    if wanted.count() != 1 or page.locator('[role=combobox][aria-expanded=true]:visible').count() > 1:
        flow.stop(f'Check the {label} shown by Oracle. There is no unique matching option.')
    wanted.click(timeout=4000)
    page.wait_for_timeout(550)
    flow.challenge()


def contact(flow):
    page, profile = flow.page, flow.profile
    if (profile.get('country') not in ('US', 'United States', 'United States of America')
            or not re.fullmatch(r'\d{5}', profile.get('postal_code') or '')
            or not all(profile.get(key) for key in CONTACT if key != 'county')):
        flow.stop('Check the contact information and US address in your profile.')
    try:
        page.locator(CONTACT['county'][1] + ':visible').wait_for(timeout=10000)
    except TimeoutError:
        flow.stop('Oracle did not finish loading the address fields.')
    page.wait_for_timeout(750)
    flow.challenge()
    controls = {key:page.locator(css + ':visible') for key, (_, css) in CONTACT.items()}
    if any(el.count() != 1 for el in controls.values()):
        flow.stop('Oracle changed its contact information fields.')
    if any(not matches(key, controls[key].input_value(), profile[key])
           for key in ('first_name', 'last_name', 'email', 'phone')):
        flow.stop('Check the name, email and phone on the signed-in Oracle account.')
    if page.locator('input[id^=af-checkbox-phonePreferredFlag-]:checked').count():
        flow.stop('Check the SMS preference on the signed-in account.')
    expected = {key:profile[key] for key in controls if key != 'county'}
    previous = {key:el.input_value() for key, el in controls.items()}
    if not matches('street_address', previous['street_address'], expected['street_address']):
        controls['street_address'].fill(expected['street_address'])
        controls['street_address'].blur()
    for key in ('postal_code', 'city', 'state'):
        choose(flow, key, expected[key])
    county = controls['county'].input_value()
    if not county or (county == previous['county'] and any(
            not matches(k, previous[k], expected[k]) for k in ('postal_code', 'city', 'state'))):
        flow.stop('Check the county for your current address. Oracle did not update it.')
    expected['county'] = county
    fields = [FormField(id='oracle_' + key, name=key, label=label, required=True,
                        type='text', raw_type='text') for key,(label, _) in CONTACT.items()]

    def prepare(values):
        for field in fields:
            derived = field.name == 'county'
            values[field.id] = Answer(value=expected[field.name], needs_review=derived,
                source='employer address' if derived else 'profile.' + field.name,
                reason='Check the county Oracle supplied for your address.' if derived else 'Saved profile.').model_dump()

    draft = flow.draft(fields, 'Contact Information', prepare=prepare)
    rows = []
    for field in fields:
        control = controls[field.name]
        actual = control.input_value()
        good = matches(field.name, actual, draft.answers[field.id].value)
        rows.append(dict(id=field.id, label=field.label, value=actual,
                         status='filled' if good and control.get_attribute('aria-invalid') != 'true' else 'unverified'))
    flow.report(fields, draft, rows)
    if page.locator(':invalid:visible,[aria-invalid=true]:visible').count():
        flow.stop('Oracle highlighted an invalid contact field.')

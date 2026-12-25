from playwright.sync_api import sync_playwright

from career_agent.deck_workday import review_answer_matches


def test_review_requires_phone_type_next_to_the_matching_contact_number():
    rows = [dict(id='1/formField-' + key, step='My Information', value=value)
            for key, value in [('countryPhoneCode', 'Example (+1)'), ('phoneNumber', '(202)-555-0100')]]
    row = dict(id='1/formField-phoneType', label='Phone Device Type', value='Mobile')
    phone = '+1 (202) 5550100 (Mobile)'
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        for label, value, expected in [
            ('Phone', phone, True),
            ('Phone', '(202) 555-0100 (Mobile)', True),
            ('Phone', '(202) 555-0101 (Mobile)', False),
            ('Phone', '(202) 555-0100 (Home)', False),
            ('Phone Device Type', 'Mobile', True),
            ('Other', phone, False),
            ('Phone', phone.replace('Mobile', 'Home'), False),
            ('Phone', phone.replace('0100', '0101'), False),
            ('Phone', phone.replace('+1', '+44'), False),
            ('Phone', phone + '<br>Other', False),
        ]:
            page.set_content(f'<main><div>{label}</div><div>{value}</div></main>')
            body = page.locator('main')
            assert review_answer_matches(body, row, rows, body.inner_text()) is expected
        browser.close()

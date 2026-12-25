from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from career_agent.oracle_contact import contact


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw, pw.chromium.launch(headless=True) as b:
        yield b


def stop(reason):
    raise ValueError(reason)


@pytest.mark.parametrize('case', ['match', 'composite', 'othercity', 'duplicate', 'stale', 'different', 'sms'])
def test_verify_address_before_next(browser, case):
    page = browser.new_page()
    page.set_content('''
        <input id=firstName-1 value=Test><input id=lastName-2 value=Person>
        <input id=email-3 value=test@example.invalid><input type=tel value=2125550100>
        <input id=addressLine1-4 value=Old><input id=city-5 value=Old>
        <input id=region2-6 value=MA><input id=postalCode-7 value=11111>
        <input id=region1-8 value=Old><input type=checkbox id=af-checkbox-phonePreferredFlag-1>
        <ul><li role=option onclick="updateAddress()">12345</li></ul>
        <button onclick="window.clicked=true">Submit</button>
        <script>function updateAddress(){
          for (const [k,v] of Object.entries({'city-5':'Example','region2-6':'NY',
                     'region1-8':window.stale?'Old':'County'}))document.getElementById(k).value=v
          document.querySelector('ul').remove()
        }</script>
    ''')
    if case in ('composite', 'othercity'):
        place = 'Example' if case == 'composite' else 'Elsewhere'
        page.locator('li').evaluate('(e,place)=>e.textContent="12345, " + place + ", NY"', place)
    if case == 'duplicate':
        page.evaluate("document.querySelector('ul').insertAdjacentHTML('beforeend','<li role=option>12345</li>')")
    if case == 'stale':
        page.evaluate('window.stale=true')
    if case == 'different':
        page.locator('#email-3').fill('other@example.invalid')
    if case == 'sms':
        page.locator('input[type=checkbox]').check()
    profile = dict(first_name='Test', last_name='Person', email='test@example.invalid', phone='212 555 0100',
                   country='US', street_address='123 Test', city='Example', state='NY', postal_code='12345')
    checked = []

    def draft(fields, title, prepare):
        values = {}
        prepare(values)
        return SimpleNamespace(answers={k: SimpleNamespace(**v) for k,v in values.items()})

    flow = SimpleNamespace(page=page, profile=profile, draft=draft, stop=stop, challenge=lambda:None,
                           report=lambda fields,draft,rows:checked.extend(rows))
    if case in ('match', 'composite'):
        contact(flow)
        assert len(checked) == 9 and all(r['status']=='filled' for r in checked)
    else:
        reason = dict(othercity='unique', duplicate='unique', stale='county', different='signed-in', sms='SMS')
        with pytest.raises(ValueError, match=reason[case]):
            contact(flow)
        assert not checked
    assert not page.evaluate('window.clicked')
    page.close()

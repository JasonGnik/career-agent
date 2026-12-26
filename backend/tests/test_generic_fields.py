import pytest
from playwright.sync_api import sync_playwright

from career_agent.generic_fields import extract_fields, submit_button


@pytest.fixture(scope='module')
def page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        yield browser.new_page()
        browser.close()


def test_application_fields_and_choices(page):
    page.set_content("""
        <form><input type=search><button>Submit</button></form>
        <form id=application>
          <input type=hidden name=secret><input hidden name=trap>
          <label for=first>First name *</label><input id=first name=first>
          <label>Email<input type=email required></label>
          <span id=number>Phone</span><input type=tel aria-labelledby=number>
          <fieldset aria-required=true><legend>Authorized to work?</legend>
            <label><input type=radio name=eligible>Yes</label>
            <label><input type=radio name=eligible>No</label>
          </fieldset>
          <fieldset><legend>Availability</legend>
            <label><input type=checkbox name=days value=1>Monday</label>
            <label><input type=checkbox name=days value=2>Tuesday</label>
          </fieldset>
          <select aria-label=Country required>
            <option value="">Choose</option><option value=US>United States</option>
          </select>
          <label>Resume<input hidden type=file accept=".pdf" required></label>
          <label><input type=checkbox>I agree</label>
          <div role=combobox aria-label=Skills aria-required=true>Choose</div>
          <button disabled>Submit application</button>
        </form>
        <form><input type=email><button>Subscribe</button></form>
    """)
    fields = extract_fields(page)
    assert [(f.label, f.type, f.required) for f in fields] == [
        ('First name', 'text', True), ('Email', 'email', True), ('Phone', 'phone', False),
        ('Authorized to work?', 'single_select', True), ('Availability', 'multi_select', False),
        ('Country', 'single_select', True), ('Resume', 'file', True), ('I agree', 'boolean', False),
        ('Skills', 'unsupported', True)]
    assert [o.value for o in fields[3].options] == ['Yes', 'No']
    assert [o.label for o in fields[4].options] == ['Monday', 'Tuesday']
    assert [o.value for o in fields[5].options] == ['US']
    assert fields[6].file_upload and fields[6].accept == '.pdf'
    assert submit_button(page).is_disabled()
    page.locator(f'[data-career-field="{fields[3].id}"]').last.check()
    assert page.get_by_label('No', exact=True).is_checked()
    assert extract_fields(page) == fields


def test_ambiguous_and_account_forms(page):
    for html in (
        '<form><input type=email><button>Sign in</button></form>',
        '<form id=application><input type=email><input type=password><button>Apply</button></form>',
        '<form><input type=email><button>Submit application</button></form>' * 2,
    ):
        page.set_content(html)
        assert not extract_fields(page)
        assert submit_button(page) is None


def test_rendered_frame_and_new_questions(page):
    page.set_content('<iframe></iframe>')
    frame = page.frames[-1]
    frame.set_content("""
        <form aria-label="Job application">
          <textarea placeholder="Why us?"></textarea>
          <button>Next</button>
        </form>
    """)
    assert [f.label for f in extract_fields(frame)] == ['Why us?']
    assert submit_button(frame) is None
    frame.locator('form').evaluate("""form => form.insertAdjacentHTML('beforeend',
        '<input name="lastName" required><input type="submit" value="Apply now">')""")
    assert [f.label for f in extract_fields(frame)] == ['Why us?', 'last Name']
    assert submit_button(frame).is_enabled()
    frame.locator('form').evaluate("form => form.insertAdjacentHTML('beforeend','<button>Submit</button>')")
    assert submit_button(frame) is None


def test_hidden_actions_and_custom_choices(page):
    page.set_content("""
        <form name=applyForm>
          <span id=title>* Resume</span><span id=hint>Choose file</span>
          <input type=file aria-labelledby="title hint">
          <label>Country<select><option>Canada</option></select></label>
          <fieldset><legend>How did you hear about us?*</legend>
            <label><i role=radio></i><input type=radio name=source value=1>Referral</label>
            <label><i role=radio></i><input type=radio name=source value=2>Other</label>
          </fieldset>
          <div>
            <span id=prompt>Available shifts</span>
            <label><input role=combobox readonly aria-labelledby=prompt></label>
            <input aria-hidden=true name=shifts required>
          </div>
          <button type=button>Next</button>
          <button type=submit hidden>Send Application</button>
        </form>
    """)
    assert [(f.label, f.type, f.required) for f in extract_fields(page)] == [
        ('Resume', 'file', True), ('Country', 'single_select', False),
        ('How did you hear about us?', 'single_select', True),
        ('Available shifts', 'unsupported', True)]
    assert submit_button(page) is None
    page.locator('button[type=submit]').evaluate('button => button.hidden = false')
    assert submit_button(page).inner_text() == 'Send Application'


def test_job_alert_beside_application_link_is_not_an_application(page):
    page.set_content("""
        <label>Select how often (in days) to receive an alert:<input type=number name=frequency></label>
        <button>Create Alert</button><button>Apply now</button>
    """)
    assert not extract_fields(page)
    assert submit_button(page) is None


def test_decorated_contact_and_attachment_labels(page):
    page.set_content("""
        <form>
            <label>Email* Required<input type=email></label>
            <label>Drop your file or upload, Upload resume<input type=file required></label>
            <button>Apply</button>
        </form>
    """)
    assert [(f.label, f.required) for f in extract_fields(page)] == [('Email', True), ('resume', True)]


def test_radio_group_uses_enclosing_question_instead_of_first_choice(page):
    page.set_content("""
        <form id=application>
          <div class="form-group">
            <label for="source">
              <span>How did you hear about us?<em> (required)</em></span>
              <div role="radiogroup">
                <label><input type="radio" name="source" value="a">Employee referral</label>
                <label><input type="radio" name="source" value="b">Online Job Board</label>
              </div>
            </label>
          </div>
        </form>
    """)
    field, = extract_fields(page)
    assert field.label == 'How did you hear about us?'
    assert field.required
    assert [option.label for option in field.options] == ['Employee referral', 'Online Job Board']

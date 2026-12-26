import pytest

from career_agent import deck_browser, generic_application, generic_walk
from career_agent.generic_application import parse_deck_posting

URL = 'https://careers.example.org/positions/88'
PROFILE = dict(first_name='Alex', last_name='Example', full_name='Alex Example',
               email='alex@example.invalid', phone='3125550142',
               answer_preferences={'draft_unverified': True}, eeo={})
JOB = dict(company='Example Studio', title='Engineer', url=URL, location='United States')

STEPS = """<title>Engineer</title>
<form id=application>
  <section id=one>
    <label>First name<input required></label>
    <label>Email<input type=email required></label>
    <button type=button onclick="one.hidden=true; two.hidden=false">Next</button>
  </section>
  <section id=two hidden>
    <label>Phone<input type=tel required></label>
    <label>Resume<input type=file required></label>
    <button type=button onclick="two.hidden=true; review.hidden=false">Continue</button>
  </section>
  <section id=review hidden>
    <p>Review your application</p>
    <button type=submit onclick="document.body.textContent='sent'">Submit application</button>
  </section>
</form>"""


@pytest.fixture
def employer(monkeypatch, tmp_path):
    original = deck_browser.open_browser
    state = {'html': STEPS, 'requests': []}

    def open_browser(pw, *, live):
        assert not live
        browser, _ = original(pw, live=False)
        context = browser.new_context(service_workers='block')

        def serve(route):
            state['requests'].append((route.request.method, route.request.url))
            route.fulfill(content_type='text/html; charset=utf-8', body=state['html'])

        context.route('**/*', serve)
        return browser, context

    monkeypatch.setattr(deck_browser, 'open_browser', open_browser)
    monkeypatch.setattr(generic_application.socket, 'getaddrinfo',
                        lambda *a, **kw: [(None, None, None, None, ('8.8.8.8', 443))])
    resume = tmp_path / 'resume.pdf'
    resume.write_bytes(b'%PDF-1.4 synthetic resume')
    state['resume'] = resume
    return state


def walk(employer):
    posting = parse_deck_posting(URL)
    with generic_application.guarded_page() as page:
        page.goto(URL, wait_until='domcontentloaded')
        return generic_walk.walk(page, posting, PROFILE, {'resume': employer['resume']}, JOB)


def test_visa_followup_uses_posting_country_and_consistent_interview_evidence(employer):
    employer['html'] = """<form id=application>
        <label>Email<input type=email required></label>
        <label>What is your current visa status? Choose Not Applicable if you do not require sponsorship.
          <select required><option value="">Choose</option><option value="f">F-1 Student</option>
          <option value="na">Not applicable</option></select></label>
        <button type=submit>Submit application</button></form>"""
    profile = dict(PROFILE, work_authorization={'United States': True}, visa_sponsorship={'United States': False})
    with generic_application.guarded_page() as page:
        page.goto(URL, wait_until='domcontentloaded')
        form = generic_walk._form(parse_deck_posting(URL), page, generic_walk.extract_fields(page))
        interview = {'work_authorization.status': 'us_citizen'}

        def draft(location, facts=interview):
            result = generic_walk.draft_page(form, profile, {}, dict(JOB, location=location), [], interview=facts)
            return result.answers[form.fields[-1].id]

        answer = draft('Chicago, IL')
        assert answer.value == 'na' and answer.needs_review
        assert not draft('United States; Canada').value
        assert not draft('Chicago, IL', {}).value
        profile['visa_sponsorship']['United States'] = True
        assert not draft('Chicago, IL').value


def test_walker_reaches_review_and_never_submits(employer):
    result = walk(employer)
    assert result['status'] == 'review', result
    assert not result['submit_clicked']
    assert [page['fields'] for page in result['pages']] == [
        ['First name', 'Email'], ['Phone', 'Resume']]
    assert result['pages'][0]['readback'][0]['value'] == 'Alex'
    assert result['pages'][1]['readback'][0]['value'] == '3125550142'
    assert all(method == 'GET' for method, _ in employer['requests'])


def test_review_page_still_fills_visible_questions(employer):
    employer['html'] = """<form id=application>
        <section id=one>
          <label>Email<input type=email required></label>
          <button type=button onclick="one.hidden=true; review.hidden=false">Next</button>
        </section>
        <section id=review hidden>
          <label>Phone<input type=tel required></label>
          <button type=submit onclick="document.body.textContent='sent'">Submit application</button>
        </section>
    </form>"""
    result = walk(employer)
    assert result['status'] == 'review', result
    assert result['pages'][-1]['readback'][0]['value'] == '3125550142'
    assert not result['submit_clicked']


def test_skill_next_label_advances_and_a_new_label_is_only_proposed(employer):
    employer['html'] = """<form id=application>
        <section id=one>
          <label>Email<input type=email required></label>
          <button type=button onclick="one.hidden=true; review.hidden=false">Save and Continue</button>
        </section>
        <section id=review hidden>
          <button type=submit onclick="document.body.textContent='sent'">Submit application</button>
        </section>
    </form>"""
    result = walk(employer)
    assert result['status'] == 'review', result
    assert result['skill'] == 'custom'
    assert not result['submit_clicked']


def test_walker_stops_when_submit_is_already_visible(employer):
    employer['html'] = """<form id=application>
        <label>Email<input type=email required></label>
        <button type=submit onclick="document.body.textContent='sent'">Submit application</button>
    </form>"""
    result = walk(employer)
    assert result['status'] == 'review', result
    assert result['pages'][0]['readback'][0]['value'] == 'alex@example.invalid'
    assert not result['submit_clicked']


def test_walker_hands_off_a_sign_in_page(employer):
    employer['html'] = """<form id=application>
        <label>Email<input type=email required></label>
        <label>Password<input type=password required></label>
        <button type=submit>Sign in</button>
    </form>"""
    result = walk(employer)
    assert result['status'] == 'needs_manual'
    assert 'sign in' in result['reason']
    assert not result['submit_clicked']


def test_page_text_lists_labels_without_a_screenshot(employer):
    posting = parse_deck_posting(URL)
    with generic_application.guarded_page() as page:
        page.goto(URL, wait_until='domcontentloaded')
        from career_agent.generic_fields import extract_fields
        text = generic_walk.page_text(extract_fields(page))
    assert 'First name' in text and 'Email' in text
    assert 'screenshot' not in text.casefold()


@pytest.mark.parametrize('label', ['Available to Start', 'If selected, when would you be available to start working?'])
def test_contact_and_availability_read_back_without_a_model(employer, label):
    employer['html'] = f"""<form id=application>
        <label>Your electronic mail address<input required></label>
        <label>City where you live<input required></label>
        <label>{label}<input required></label>
        <button>Submit application</button>
    </form>"""
    profile = dict(PROFILE, city='Chicago', start_date='2030-01-01')
    with generic_application.guarded_page() as page:
        page.goto(URL)
        result = generic_walk.walk(page, parse_deck_posting(URL), profile, {}, JOB,
                                   model={'ask': lambda *_: pytest.fail('Unexpected model call')})
    assert result['status'] == 'review'
    assert [row['value'] for row in result['pages'][0]['readback']] == [
        PROFILE['email'], 'Chicago', '2030-01-01']
    assert not result['submit_clicked']


def test_contact_alias_does_not_disclose_applicant_email_to_reference_section(employer):
    employer['html'] = """<form id=application>
        <fieldset><legend>Reference</legend><label>Your electronic mail address<input required></label></fieldset>
        <button>Submit application</button>
    </form>"""
    result = walk(employer)
    assert result['status'] == 'needs_manual'
    assert not result['draft'].answers['generic_0'].value


def test_revealed_questions_stay_on_the_same_card_and_replay_by_question(employer):
    employer['html'] = """<form id=application>
        <label>First name<input required oninput="more.hidden=false"></label>
        <section hidden id=more>
          <label>Last name<input required oninput="contact.hidden=false"></label>
          <label hidden id=contact>Phone<input required type=tel></label>
        </section>
        <label>Email<input required type=email></label>
        <button type=submit>Submit application</button>
    </form>"""
    posting = parse_deck_posting(URL)
    with generic_application.guarded_page() as page:
        page.goto(URL)
        discovered = generic_walk.walk(page, posting, PROFILE, {}, JOB, collect=True)
        assert discovered['status'] == 'review'
        assert [f.label for f in discovered['fields']] == ['First name', 'Last name', 'Phone', 'Email']
        assert len(discovered['pages']) == 1
        saved = {'0:' + k: v for k, v in discovered['pages'][0]['answers'].items()}
        page.reload()
        replay = generic_walk.walk(page, posting, {}, {}, JOB, approved=saved, expected=discovered['fields'])
        assert replay['status'] == 'review'
        assert page.locator('input').evaluate_all('els=>els.map(e=>e.value)') == [
            'Alex', 'Example', '3125550142', 'alex@example.invalid']


@pytest.mark.parametrize('effect', ['this.form.elements[0].value="Someone else"', 'more.hidden=true'])
def test_revealed_question_cannot_erase_or_replace_an_answer(employer, effect):
    employer['html'] = f"""<form id=application>
        <label>First name<input required oninput="more.hidden=false"></label>
        <label hidden id=more>Last name<input required oninput='{effect}'></label>
        <button type=submit>Submit application</button>
    </form>"""
    assert walk(employer)['status'] == 'needs_manual'

from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from career_agent import deck_browser, generic_application
from career_agent.ats_drafting import Draft
from career_agent.ats_schema import coverage
from career_agent.deck_greenhouse import read_deck_form
from career_agent.generic_application import parse_deck_posting

URL = 'https://careers.example.org/positions/39'
HTML = """<title>Test role</title><form id=application>
<label>Full name<input required oninput="fetch('/save', {method:'POST'})"></label>
<label>Email<input type=email required></label>
<label>Location<select required><option></option><option value=ny>New York</option></select></label>
<label>Resume<input type=file required></label>
<button onclick="document.body.textContent='sent'">Submit application</button></form>"""


@pytest.fixture
def employer(monkeypatch):
    original = deck_browser.open_browser
    state = {'html': HTML, 'requests': []}

    def open_browser(pw, *, live):
        assert not live
        browser, _ = original(pw, live=False)
        context = browser.new_context(service_workers='block')

        def serve(route):
            state['requests'].append((route.request.method, route.request.url))
            documents = {URL: '<a href="/positions/39/apply">Apply now</a>', URL + '/apply': state['html']}
            documents.update(state.get("routes", {}))
            route.fulfill(content_type='text/html; charset=utf-8', body=documents[route.request.url])

        context.route('**/*', serve)
        return browser, context

    monkeypatch.setattr(deck_browser, 'open_browser', open_browser)
    return state


@pytest.mark.parametrize('change, expected', [
    ('', 'dry_run_filled'), ('disabled', 'needs_manual'), ('changed', 'needs_manual'),
    ('erase', 'needs_manual'), ('conditional', 'needs_manual'),
])
def test_guarded_application(employer, tmp_path, change, expected):
    if change == 'disabled':
        employer['html'] = HTML.replace('<button', '<button disabled')
    if change in ('erase', 'conditional'):
        effect = "this.value=''" if change == 'erase' else "this.form.append(document.createElement('input'))"
        employer['html'] = HTML.replace('type=email', f'type=email oninput="{effect}"')
    form = read_deck_form(parse_deck_posting(URL))
    if change == 'changed':
        employer['html'] = HTML.replace('Full name', 'Former name')
    answers = {field.id: dict(value=value, needs_review=True) for field, value in
               zip(form.fields, ['Test Candidate', 'test@example.org', 'ny', 'resume'], strict=True)}
    draft = Draft(answers=answers, **coverage(form.fields, answers.keys()))
    result = deck_browser.fill_approved(form, draft, {}, {}, 'Test', tmp_path / 'page.png')
    assert result['status'] == expected, result
    assert not result['submit_clicked']
    assert employer['requests'] == [('GET', URL), ('GET', URL + '/apply')] * 2
    if not change:
        assert [r['status'] for r in result['readback']] == ['filled'] * 4
        assert result['readback'][-1]['sha256']


@pytest.mark.parametrize('url', ['https://127.0.0.1/jobs', 'https://name@careers.example.org/x',
    'http://jobs.company.org/a', 'https://jobs.lever.co/example', 'https://careers.example.org/%2e%2e/39',
    'https://jobs.example.org/x?gh_jid=12', 'https://foo.local/jobs'])
def test_no_generic_fallback_for_unsafe_or_ambiguous_postings(url):
    assert parse_deck_posting(url) is None


@pytest.mark.parametrize('url,suffix', [
    ('https://jobs.jobvite.com/acme/job/A12', '/apply'),
    ('https://apply.workable.com/acme/j/A12', '/apply/'),
])
def test_tracking_parameters_follow_the_form_but_do_not_identify_a_new_job(employer, url, suffix):
    from career_agent.apply_deck import submission_identity

    query = '?fr=false&nl=1'
    employer['routes'] = {url + suffix + query: HTML}
    posting = parse_deck_posting(url + query)
    form = read_deck_form(posting)
    assert form.source_url == url + suffix + query
    assert form.apply_url == url + query
    assert form.job_id == parse_deck_posting(url + suffix).job_id == parse_deck_posting(url).job_id
    assert submission_identity(form.source_url) == submission_identity(url)
    assert submission_identity(form.source_url) != submission_identity(url.replace('acme', 'other'))
    assert submission_identity(form.source_url) != submission_identity(url.replace('A12', 'A13'))


@pytest.fixture
def workable_short(monkeypatch):
    page = Mock(short='https://apply.workable.com/j/A12', target='https://apply.workable.com/acme-co/j/A12/')
    page.frames = [page]
    page.title.return_value = 'Example role'

    def visit(url, **kwargs):
        page.url = page.target if url == page.short else url
        return Mock(status=200)

    page.goto.side_effect = visit
    field = dict(id='email', name='email', label='Email', type='email', raw_type='email', required=True)
    monkeypatch.setattr(generic_application, 'extract_fields', lambda frame: [field])
    return page


def test_workable_short_link_binds_the_reviewed_employer(workable_short, monkeypatch):
    page = workable_short
    posting = parse_deck_posting(page.short)
    _, form = generic_application.locate(page, posting)
    assert form.apply_url == page.short and form.job_id == posting.job_id
    assert form.source_url == 'https://apply.workable.com/acme-co/j/A12/apply/'

    page.target = 'https://apply.workable.com/another/j/A12/'
    monkeypatch.setattr(generic_application, 'guarded_page', lambda: nullcontext(page))
    with pytest.raises(ValueError):
        generic_application.survey_application(posting, {}, {}, {}, expected_source=form.source_url)
    with pytest.raises(ValueError):
        generic_application.prove(page, form, None, {}, {}, {})
    assert [call.args[0] for call in page.goto.call_args_list] == [page.short, form.source_url, page.short, page.short]


@pytest.mark.parametrize('target', [
    'https://apply.workable.com/acme-co/j/A13/',
    'https://apply.workable.com/acme-co/j/A12/?job=13',
    'https://apply.workable.com/%2e%2e/j/A12/',
    'https://other.workable.com/acme-co/j/A12/',
])
def test_workable_short_link_refuses_ambiguous_redirects(workable_short, target):
    workable_short.target = target
    with pytest.raises(ValueError):
        generic_application.locate(workable_short, parse_deck_posting(workable_short.short))
    assert workable_short.goto.call_count == 1


def test_other_employer_in_same_host_frame_is_not_the_posting(employer):
    root = 'https://jobs.jobvite.com'
    url = root + '/acme/job/A12/apply'
    employer['routes'] = {
        url: '<iframe src="/another/job/A12/apply"></iframe>',
        root + '/another/job/A12/apply': HTML,
    }
    with pytest.raises(ValueError, match='does not match this posting'):
        read_deck_form(parse_deck_posting(url))


def test_query_identified_jobs_remain_distinct():
    from career_agent.apply_deck import submission_identity

    url = 'https://company.taleo.net/careersection/2/jobdetail.ftl?job='
    assert submission_identity(url + '21') != submission_identity(url + '22')


def test_review_apply_approves_the_displayed_card_once(employer, tmp_path):
    from career_agent import apply_deck as deck
    from career_agent.deck_offline import seed
    from career_agent.finder.backlog import Backlog
    from career_agent.store import Store

    employer['html'] = """<form id=application>
        <label>First name<input required></label>
        <label>Email<input type=email required></label>
        <fieldset><legend>Contact method</legend>
            <label><input style="width:0" type=radio name=method value=email>Email me</label>
            <label><input style="width:0" type=radio name=method value=phone>Phone me</label>
        </fieldset>
        <button>Send application</button>
    </form>"""
    store = Store(tmp_path / 'deck-offline')
    scope = 'local-candidate'
    Backlog(store, scope)
    seed(store, scope)
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET posting=json_set(posting,'$.url',?)", (URL,))
    deck.enqueue_prep(store, scope, 1)
    deck.execute_deck(store, store.claim())
    review = deck.cache_prepared_review(store, scope, 1)
    assert review['job']['web_fill_supported']
    fields = review['form']['fields']
    assert review['answers'][fields[1]['id']]['value'] == 'candidate@example.invalid'
    reviewed = {key: review['answers'][key]['value'] for key in review['review_question_ids']}
    card = deck.decide(store, scope, 1, action='accept', version=review['version'],
                       reviewed_snapshot=review['review_snapshot'], reviewed_answers=reviewed,
                       edits={fields[2]['id']: 'email'})
    assert card['accepted_at'] and not card['authorized_submit']
    result = deck.execute_deck(store, store.claim())
    assert result['status'] == 'dry_run_filled', result.get('reason')
    assert result['readback'][-1]['value'] == ['email']
    assert not result['submit_clicked']


def test_eligibility_list_is_never_guessed_or_silently_blocked(employer, tmp_path):
    from career_agent import apply_deck as deck
    from career_agent.deck_offline import seed
    from career_agent.finder.backlog import Backlog
    from career_agent.store import Store

    employer['html'] = """<form id=application>
        <label>Email<input type=email required></label>
        <label>Which security clearance do you hold?<select required>
          <option value="">Choose</option><option>Secret</option><option>Top Secret</option>
        </select></label><button>Submit application</button></form>"""
    store = Store(tmp_path / 'deck-offline')
    scope = 'local-candidate'
    Backlog(store, scope)
    seed(store, scope)
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET posting=json_set(posting,'$.url',?)", (URL,))
    deck.enqueue_prep(store, scope, 1)
    deck.execute_deck(store, store.claim())
    review = deck.cache_prepared_review(store, scope, 1)
    key, = review['eligibility_handoffs']
    answer = review['answers'][key]
    assert not answer['value'] and answer['needs_review'] and 'left this blank' in answer['reason']
    reviewed = {k: review['answers'][k]['value'] for k in review['review_question_ids']}
    accepted = deck.decide(store, scope, 1, action='accept', version=review['version'],
                           reviewed_snapshot=review['review_snapshot'], reviewed_answers=reviewed)
    assert accepted['accepted_at'] and not accepted['authorized_submit']
    result = deck.execute_deck(store, store.claim())
    assert result['status'] == 'needs_manual' and 'security clearance' in result['reason']
    assert result['readback'][0]['status'] == 'filled'
    assert result['readback'][1]['status'] == 'unverified'
    assert not result['submit_clicked']


def test_lazy_menu_proves_selected_label_without_guessing(employer, tmp_path):
    employer['html'] = """<form id=application>
        <input readonly role=combobox aria-label=Shift aria-controls=shift aria-expanded=false
            onkeydown="if(event.key==='ArrowDown') shift.hidden=false" onblur="shift.hidden=true">
        <div role=listbox id=shift hidden onmousedown="event.preventDefault()">
            <div role=option onclick="document.querySelector('input').value='Day';shift.hidden=true">Day</div>
            <div role=option onclick="document.querySelector('input').value='Night';shift.hidden=true">Night</div>
        </div>
        <button>Submit application</button></form>"""
    form = read_deck_form(parse_deck_posting(URL))
    field, = form.fields
    assert [o.label for o in field.options] == ['Day', 'Night']
    draft = Draft(answers={field.id: dict(value='Night')}, **coverage(form.fields, {field.id}))
    result = deck_browser.fill_approved(form, draft, {}, {}, 'Test', tmp_path / 'page.png')
    assert result['status'] == 'dry_run_filled', result
    assert result['readback'][0]['value'] == 'Night'


@pytest.mark.parametrize('next_type, extra, expected', [
    ('button', '', 'dry_run_filled'),
    ('submit', '', 'dry_run_filled'),
    ('button', "this.form.append(document.createElement('input'))", 'needs_manual'),
])
def test_next_is_distinct_from_a_submit_action(employer, tmp_path, next_type, extra, expected):
    employer['html'] = f"""<form id=application>
        <label>Email<input type=email required></label>
        <button type={next_type} onclick="send.hidden=false; this.hidden=true; {extra}">Next →</button>
        <button id=send type=submit hidden onclick="document.body.textContent='sent'">Send application</button>
    </form>"""
    form = read_deck_form(parse_deck_posting(URL))
    key = form.fields[0].id
    draft = Draft(answers={key: dict(value='test@example.org')}, **coverage(form.fields, {key}))
    result = deck_browser.fill_approved(form, draft, {}, {}, 'Test', tmp_path / 'page.png')
    assert result['status'] == expected, result
    assert not result['submit_clicked']


def test_unsupported_card_can_be_prepared_again_without_a_prior_attempt(employer, tmp_path):
    from career_agent import apply_deck as deck
    from career_agent.deck_offline import seed
    from career_agent.finder.backlog import Backlog
    from career_agent.store import Store

    store = Store(tmp_path / 'deck-offline')
    scope = 'local-candidate'
    Backlog(store, scope)
    seed(store, scope)
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET posting=json_set(posting,'$.url',?)", (URL,))
    deck.enqueue_prep(store, scope, 1)
    ready = deck.execute_deck(store, store.claim())
    old = dict(ready, status='unsupported', reason='Manual')
    for key in ('answers', 'form'):
        old.pop(key)
    assert deck.retryable_card(old, {})
    assert not deck.retryable_card(old, {'submitted_at': 'yesterday'})
    assert not deck.retryable_card(dict(old, accepted_at='yesterday'), {})
    store.put(scope, deck.KIND, deck.app_id(1), old)
    store.remove(scope, 'application', deck.app_id(1))
    deck.enqueue_prep(store, scope, 1, from_review=True, retry=True)
    with pytest.raises(ValueError):
        deck.enqueue_prep(store, scope, 1, from_review=True, retry=True)
    card = deck.execute_deck(store, store.claim())
    assert card['form']['ats'] == 'custom' and not card.get('accepted_at')


def test_owned_listbox_reads_closed_label(employer, tmp_path):
    employer['html'] = """<form id=application>
        <div role=combobox tabindex=0 aria-label=Shift aria-owns=shift aria-expanded=false
            onkeydown="shift.hidden=event.key!=='ArrowDown'; this.ariaExpanded=String(!shift.hidden)">
            <span id=chosen>--</span>
            <div role=listbox id=shift hidden onclick="chosen.textContent=event.target.textContent;
                  shift.hidden=true;this.parentNode.ariaExpanded='false'">
                <div role=option>--</div><div role=option>Day</div><div role=option>Night</div>
            </div>
        </div>
        <button>Submit application</button></form>"""
    form = read_deck_form(parse_deck_posting(URL))
    field, = form.fields
    assert [o.label for o in field.options] == ['Day', 'Night']
    draft = Draft(answers={field.id: dict(value='Night')}, **coverage(form.fields, {field.id}))
    result = deck_browser.fill_approved(form, draft, {}, {}, 'Test', tmp_path / 'page.png')
    assert result['status'] == 'dry_run_filled', result
    assert result['readback'][0]['value'] == 'Night'


def test_approved_single_checkbox_is_verified_by_checked_state(employer, tmp_path):
    employer['html'] = """<form id=application>
        <label>I acknowledge<input type=checkbox required></label>
        <button>Submit application</button>
    </form>"""
    form = read_deck_form(parse_deck_posting(URL))
    key = form.fields[0].id
    draft = Draft(answers={key: dict(value='Yes')}, **coverage(form.fields, {key}))
    result = deck_browser.fill_approved(form, draft, {}, {}, 'Test', tmp_path / 'page.png')
    assert result['status'] == 'dry_run_filled', result
    assert result['readback'][0]['status'] == 'filled'
    assert not result['submit_clicked']

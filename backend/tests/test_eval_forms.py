"""Offline application replicas. Time fill and verified readback on an already open tab."""
from collections import Counter
import hashlib
import json
from time import perf_counter

from playwright.sync_api import Locator, Page, sync_playwright
import pytest

from career_agent.ats_drafting import draft_form
from career_agent.ats_filler import fill_fields, prepare_route, readback
from career_agent.ats_schema import ApplicationForm
from career_agent.deck_answers import ApplyProfile
from career_agent.store import Store
from career_agent.workday_fields import fill_step
from test_ats_filler import PROFILE, SAVED, replica, serve


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw:
        chromium = pw.chromium.launch(headless=True)
        yield chromium
        chromium.close()


@pytest.fixture
def page(browser):
    with browser.new_context(service_workers='block') as context:
        yield context.new_page()


def count_steps(monkeypatch):
    """Count public browser operations used by the replicas, excluding locator construction."""
    steps = Counter()

    def instrument(method):
        def counted(*args, **kwargs):
            steps[method.__name__] += 1
            return method(*args, **kwargs)
        return counted

    for cls, methods in [
        (Page, 'evaluate wait_for_function wait_for_timeout'),
        (Locator, 'count evaluate evaluate_all all get_attribute is_disabled is_checked input_value '
                  'all_text_contents wait_for fill blur select_option set_input_files click check set_checked'),
    ]:
        for name in methods.split():
            monkeypatch.setattr(cls, name, instrument(getattr(cls, name)))
    return steps


STEP_BUDGET = {'greenhouse': 87, 'lever': 54, 'ashby': 82, 'workday': 33}


def report(ats, mapped, answered, required, steps, started):
    print(json.dumps(dict(ats=ats, mapped=mapped, answered_required=answered, required=required, browser_steps=steps.total(),
                          operations=steps, fill_readback_ms=round((perf_counter() - started) * 1000, 1))))
    assert 0 < steps.total() <= STEP_BUDGET[ats]


@pytest.mark.parametrize('board,required', [('airbnb', 6), ('spotify', 5), ('openai', 5)], ids=['airbnb', 'spotify', 'openai'])
def test_selector_fill_and_verified_readback(tmp_path, board, required, page, monkeypatch):
    _, form, expected = replica(board)
    files = {'resume': tmp_path / 'tailored.pdf', 'cover_letter': tmp_path / 'letter.pdf'}
    for role, path in files.items():
        path.write_bytes(b'%PDF-fixture-' + role.encode())
    draft = draft_form(form, {**PROFILE, 'answers': SAVED}, {k: v.name for k, v in files.items()}, job={'country': 'US'})
    assert draft.field_coverage == 1
    requests = serve(page.context, form)
    page.route('**/*', lambda r: prepare_route(r, form.apply_url))
    page.goto(form.apply_url)
    steps = count_steps(monkeypatch)
    started = perf_counter()
    result = fill_fields(page, form, draft, files)
    fields = readback(page, form)
    report(form.ats, len(fields), result['answered_required'], result['required_fields'], steps, started)
    assert result['failures'] == {} and result['field_coverage'] == 1 and not result['submitted']
    assert result['answered_required'] == required
    assert {f['id']: f['raw_value'] for f in fields} == expected
    assert all(f['sha256'] == hashlib.sha256((tmp_path / f['value']).read_bytes()).hexdigest()
               for f in fields if f['type'] == 'file')
    assert page.locator('form').evaluate('f=>f.checkValidity()')
    assert page.evaluate('window.__careerSubmitOnce === undefined && !submitClicks && !submitEvents')
    assert requests == [('GET', form.apply_url)]


def test_workday_step(tmp_path, page, monkeypatch):
    page.route('**/*', lambda route: route.abort())
    page.set_content("""
        <label>Given Name<input data-automation-id="legalNameSection_firstName" required></label>
        <label>Family Name<input data-automation-id="legalNameSection_lastName" required></label>
        <label>Email<input data-automation-id="email" type="email" required></label>
        <label>Which instrument certification do you hold?<input data-automation-id="certification" required></label>
    """)
    store = Store(tmp_path / 'candidate')
    form = ApplicationForm(ats='workday', board='test', job_id='1', title='Role', apply_url='', source_url='', fields=[])
    card = {'job': {'company': 'Example Instruments'}}
    steps = count_steps(monkeypatch)
    started = perf_counter()
    rows, gaps, fields, _ = fill_step(page, form, 'My Information', store, 'candidate', card,
                                     PROFILE, ApplyProfile(), [], tmp_path, False, originals=False, written={})
    report(form.ats, len(rows), len(fields) - len(gaps), len(fields), steps, started)
    assert [row['status'] for row in rows] == ['filled', 'filled', 'filled', 'blank-required']
    assert len(fields) == 4 and all(f.required for f in fields)
    assert [f.name for f in gaps] == ['certification']
    assert page.locator('input').evaluate_all('els=>els.map(e=>e.value)') == ['Robin', 'River', PROFILE['email'], '']


@pytest.mark.parametrize('other', ['text', 'email'])
def test_ambiguous_controls_stay_blank(page, other):
    _, form, _ = replica('airbnb')
    field = next(f for f in form.fields if f.id == 'first_name')
    form = form.model_copy(update={'fields': [field]})
    draft = draft_form(form, PROFILE, {}, job={'country': 'US'})
    page.route('**/*', lambda route: route.fulfill(content_type='text/html',
               body=f'<input name="first_name"><input name="first_name" type="{other}">'))
    page.goto(form.apply_url)
    result = fill_fields(page, form, draft, {})
    assert result['selector_handoffs'] == ['first_name']
    assert page.locator('input').evaluate_all('els=>els.map(e=>e.value)') == ['', '']

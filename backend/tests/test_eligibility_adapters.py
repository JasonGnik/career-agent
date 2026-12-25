import pytest
from playwright.sync_api import sync_playwright

from career_agent.applying import OBSERVE, fill_combobox, verified_answer
from career_agent.ats_drafting import Answer
from career_agent.ats_schema import ApplicationForm, FormField
from career_agent.deck_answers import load_profile
from career_agent.store import Store
from career_agent.workday_fields import choose_prompt, fill_step


@pytest.fixture
def page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        yield browser.new_page()
        browser.close()


def test_workday_preselected_clearances_return_to_review_even_when_optional(page, tmp_path):
    page.set_content("""
        <main><div data-automation-id="formField-status">
          <label>Active Security Clearance(s)<select>
            <option value="1">Top Secret</option><option value="2">Never held a clearance</option>
          </select></label>
        </div>
        <div data-automation-id="formField-visa">
          <label>Visa type<select required><option value="x">H-1B</option><option value="y">TN</option>
          </select></label>
        </div></main>""")
    store = Store(tmp_path)
    profile, _, cfg = load_profile(store, 'local-candidate')
    form = ApplicationForm(ats='workday', board='test', title='Analyst', job_id='1', source_url='',
                           apply_url='', fields=[])
    card = dict(job=dict(company='Example', title='Analyst', location='United States', url='https://example.test/'))
    rows, gaps, _, answers = fill_step(page, form, 'Application Questions 1', store, 'local-candidate',
                                     card, profile, cfg, [], tmp_path, False, originals=True, written={})
    assert len(gaps) == len(rows) == 2
    assert all(a['value'] is None and a['needs_review'] for a in answers.values())
    assert all(row['status'] == 'mismatch' for row in rows)


def test_workday_never_uses_a_shorter_or_prefilled_clearance(page):
    page.set_content("""
        <button data-career-field="level" onclick="menu.hidden=false">Secret</button>
        <div id="menu" hidden><button role="option" onclick="document.title='chosen'">Secret</button></div>
    """)
    control = page.locator('[data-career-field=level]')
    field = FormField(id='level', name='level', label='Security clearance', type='single_select',
                      raw_type='prompt', required=True)
    for value in (None, 'Top Secret'):
        result = choose_prompt(page, control, field, lambda _: Answer(value=value, needs_review=False))
        assert result.value is None and result.needs_review
        assert page.title() == ''
    result = choose_prompt(page, control, field, lambda _: Answer(value='Secret', needs_review=False))
    assert result.value == 'Secret' and page.title() == 'chosen'


def test_duplicate_eligibility_options_are_ambiguous(page):
    page.set_content("""
        <label>Security clearance<input role="combobox" aria-controls="choices"></label>
        <div id="choices" role="listbox">
            <div role="option" onclick="document.title='chosen'">Secret</div>
            <div role="option">Secret</div>
        </div>
    """)
    control = next(c for c in page.evaluate(OBSERVE)['controls'] if c.get('role') == 'combobox')
    with pytest.raises(ValueError):
        fill_combobox(page, control, 'Secret')
    assert page.title() == ''
    target = dict(tag='select', type='select-one', label='Security clearance',
                  options=[dict(value='1', label='Top Secret'), dict(value='1', label='Secret')])
    with pytest.raises(ValueError):
        verified_answer(target, dict(answers={'Security clearance': 'Secret'}))


@pytest.mark.parametrize('label, choice, options', [
    ('Security clearance', 'No', [('No', 'Top Secret'), ('other', 'Expired')]),
    ('Which status?', 'No', [('No', 'U.S. citizen'), ('other', 'Noncitizen')]),
    ('Security clearance', 'No', [('a', 'Top Secret'), ('a', 'No')]),
    ('Do you require visa sponsorship?', 'No', [('a', 'Yes'), ('a', 'No')]),
])
def test_eligibility_answers_require_a_unique_value_and_matching_label(label, choice, options):
    from career_agent.ats_drafting import draft_form

    field = FormField(id='q', name='q', label=label, type='single_select', raw_type='select', required=True,
                      options=[dict(value=value, label=text) for value, text in options])
    form = ApplicationForm(ats='greenhouse', board='example', title='Analyst', job_id='1', source_url='',
                           apply_url='', fields=[field], country='United States')
    profile = dict(visa_sponsorship={'United States': False}, answers={label: choice})
    answer = draft_form(form, profile, {}).answers['q']
    assert answer.value is None and answer.needs_review


def test_employer_menu_drift_never_selects_an_unapproved_clearance(page):
    from career_agent.ats_filler import _set

    field = FormField(id='q', name='q', label='Security clearance', type='single_select', raw_type='select',
                      required=True, options=[dict(value='1', label='None')])
    for changed in ('<option value="1">Secret</option>',
                    '<option value="1">Top Secret</option><option value="1">None</option>'):
        page.set_content(f'<select><option value="">Select</option>{changed}</select>')
        control = page.locator('select')
        with pytest.raises(ValueError):
            _set(page, control, 'select-one', field, '1')
        assert control.input_value() == ''

    page.set_content('<label><input type="radio" value="1">Top Secret</label>')
    radio = page.get_by_role('radio')
    with pytest.raises(ValueError):
        _set(page, radio, 'radio', field, '1')
    assert not radio.is_checked()
    page.set_content('<label><input type="radio" value="1">None</label>')
    assert _set(page, radio, 'radio', field, '1') == ['1']
    assert radio.is_checked()

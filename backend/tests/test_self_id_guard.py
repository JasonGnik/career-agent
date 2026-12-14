import pytest
from playwright.sync_api import sync_playwright

from career_agent.application_submission import review_submit_target
from career_agent.ats_drafting import draft_form
from career_agent.ats_filler import fill_fields, readback
from career_agent.ats_forms import greenhouse_fields
from career_agent.ats_schema import ApplicationForm
from career_agent.deck_answers import survey_answer
from career_agent.deck_browser import verified_fields


DECLINE = "I don't wish to answer"
JOB = dict(url='https://job-boards.greenhouse.io/synthetic/jobs/123', company='Synthetic')
CASES = [
    ('gender', 'Gender', 'Female', 'Male'),
    ('hispanic_ethnicity', 'Are you Hispanic or Latino?', 'Yes', 'No'),
    ('veteran_status', 'Veteran Status', 'I am a protected veteran', 'I am not a protected veteran'),
]


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw:
        chromium = pw.chromium.launch(headless=True)
        yield chromium
        chromium.close()


@pytest.fixture(params=CASES, ids=[case[0] for case in CASES])
def form(request):
    name, label, first, second = request.param
    options = [dict(value=str(i), label=text) for i, text in enumerate((first, second, DECLINE), 1)]
    control = dict(name=name, type='multi_value_single_select', values=options)
    question = dict(label=label, required=False, fields=[control])
    fields = greenhouse_fields(dict(compliance=[dict(type='eeoc', questions=[question])]))
    return ApplicationForm(ats='greenhouse', board='synthetic', job_id='123', title='Test',
                           apply_url="about:blank", source_url=JOB['url'], fields=fields)


@pytest.fixture
def survey(browser, form):
    field, = form.fields
    name, label = field.name, field.label
    first, second, _ = [option.label for option in field.options]
    page = browser.new_page(offline=True, service_workers='block')
    page.set_default_timeout(2000)
    page.set_content(f"""
        <form id="application-form">
          <label for="{name}">{label}</label>
          <select id="{name}" name="{name}">
            <option value="">Select...</option>
            <option value="1" selected>{first}</option>
            <option value="2">{second}</option>
            <option value="3">{DECLINE}</option>
          </select>
        </form>""")
    yield page, form
    page.close()


def test_default_answers_are_blank_or_decline(form):
    field, = form.fields
    assert draft_form(form, {}, {}).answers[field.id].value in (None, '', '3')
    assert survey_answer(field, {}, ats='greenhouse').value in (None, '', '3')


@pytest.mark.parametrize('approved', [False, True])
def test_matching_fill_and_readback_alone_cannot_approve_a_prefill(form, approved):
    field, = form.fields
    answers = {field.id: field.options[1].label} if approved else {}
    draft = draft_form(form, {}, {}, job_answers=answers)
    assert draft.answers[field.id].value == ('2' if approved else None)
    observed = {field.id: dict(id=field.id, raw_value=['1'], value=field.options[0].label)}
    expected = {field.id: ['1']}
    assert field.id not in verified_fields(form, draft, observed, expected, {}, '')


def test_optional_defaults_do_not_leave_a_disclosure(survey):
    page, form = survey
    field, = form.fields
    draft = draft_form(form, {}, {})
    draft.answers[field.id] = survey_answer(field, {}, ats='greenhouse')
    assert draft.answers[field.id].value in (None, '', '3')
    assert page.locator('select').input_value() == '1'
    report = fill_fields(page, form, draft, {})
    assert not report['submitted']
    assert page.locator('select').input_value() in ('', '3')


def test_verified_selection_must_still_match_approval(survey):
    page, form = survey
    field, = form.fields
    draft = draft_form(form, {}, {}, job_answers={field.id: field.options[1].label})
    report = fill_fields(page, form, draft, {})
    assert page.locator('select').input_value() == '2'

    def verified():
        observed = {row['id']: row for row in readback(page, form)}
        assert field.id in observed
        return verified_fields(form, draft, observed, report['verified_values'], {}, '')

    assert field.id in verified()
    page.select_option('select', '1')
    assert field.id not in verified()


@pytest.mark.parametrize('selected, approved, allowed', [
    ('1', None, False), ('2', None, False), ('', None, True), ('3', None, True),
    ('2', '2', True), ('1', '2', False),
])
def test_final_review_requires_approval_for_disclosure(form, selected, approved, allowed):
    field, = form.fields
    labels = {option.value: option.label for option in field.options}
    observation = dict(url=JOB['url'], text='Synthetic resume.pdf', controls=[
        dict(type='submit', label='Submit application', required=False),
    ])
    values = [
        dict(type='text', label='First Name', value='Alex'),
        dict(type='text', label='Last Name', value='Test'),
        dict(type='email', label='Email', value='alex@example.invalid'),
        dict(type='select-one', label=field.label, name=field.name, id=field.id,
             value=labels.get(selected, ''), required=False),
    ]
    answers = {field.label: labels[approved]} if approved else {}
    profile = dict(first_name='Alex', last_name='Test', email='alex@example.invalid', answers=answers)
    steps = [dict(action='contact_step_observed'), dict(action='upload_resume')]
    try:
        target = review_submit_target(observation, JOB, profile, dict(storage_key='resume.pdf'),
                                      steps, JOB['url'], values)
    except ValueError:
        if allowed:
            raise
        return
    assert bool(target) == allowed

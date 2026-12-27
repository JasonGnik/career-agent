"""Offline replicas of the Parloa, Together AI and Lever readbacks."""
from unittest.mock import MagicMock

import pytest

from career_agent import deck_browser
from career_agent.apply_deck import reconcile_form
from career_agent.ats_drafting import Draft
from career_agent.ats_filler import equivalent
from career_agent.ats_schema import ApplicationForm, FormField, coverage


@pytest.fixture
def dry_run(tmp_path, monkeypatch):
    def run(ats, markup, fields, values, url='https://example.invalid/application', *, sources=None):
        def open_browser(pw, *, live, proxy=None):
            assert not live
            browser = pw.chromium.launch(headless=True)
            context = browser.new_context()
            context.on('page', lambda page: page.route('**/*', lambda route: route.fulfill(
                content_type='text/html; charset=utf-8', body=f'<form id="application-form">{markup}</form>')))
            return browser, context

        monkeypatch.setattr(deck_browser, 'open_browser', open_browser)
        form = ApplicationForm(ats=ats, board='example', job_id='1', title='Engineer',
                               apply_url=url, source_url='', fields=fields)
        answers = {f.id: dict(value=values.get(f.id), source=(sources or {}).get(f.id, 'job_answer')) for f in fields}
        draft = Draft(answers=answers, **coverage(fields, set(values)))
        result = deck_browser.fill_approved(form, draft, {}, {}, 'Example', tmp_path/'proof.png')
        assert not result['submit_clicked']
        return result
    return run


def test_parloa_location_survives_delayed_selection_and_state_expansion(dry_run):
    location = FormField(id='_systemfield_location', name='_systemfield_location', label='Location',
                         type='location', raw_type='Location', required=True)
    markup = """
        <div data-field-path="_systemfield_location"><input role="combobox" required></div>
        <div role="option">Chicago, Illinois, United States</div>
        <div role="option">Chicago Heights, Illinois, United States</div>
        <script>
        document.querySelector('[role=option]').onclick=()=>{
            const input=document.querySelector('input');
            setTimeout(()=>input.value='Chicago, IL',120);
        };
        </script>"""
    result = dry_run('ashby', markup, [location], {location.id: 'Chicago, IL, United States'})
    assert result['status'] == 'dry_run_filled'
    assert result['readback'][0]['value'] == 'Chicago, IL'
    for rejected in ('Chicago', 'Chicago, OH', 'Chicago Heights, IL', 'Chicago, IL, Canada', ''):
        assert not equivalent(location, rejected, 'Chicago, Illinois, United States')


RESUME = FormField(id='resume', name='resume', label='Resume', type='file', raw_type='file',
                   file_upload=True, required=True, alternative_group='resume')


def test_ashby_binds_phone_apart_from_sms_and_preserves_the_approved_option_value(dry_run):
    fields = [
        FormField(id='phone', name='phone', label='Phone', type='phone', raw_type='Phone', required=True),
        FormField(id='work', name='work', label='Authorized to work?', type='single_select',
                  raw_type='ValueSelect', required=True,
                  options=[dict(value='Yes ', label='Yes '), dict(value='No', label='No')]),
    ]
    markup = """
        <div data-field-path="phone">
          <input type="tel" name="phone" required>
          <label><input name="sms" type="radio" onchange="phone.value=''">Yes</label>
          <label><input name="sms" type="radio" onchange="phone.value=''">No</label>
        </div>
        <div data-field-path="work">
          <label><input name="work" type="radio">Yes</label>
          <label><input name="work" type="radio">No</label>
        </div>"""
    result = dry_run('ashby', markup, fields, {'phone': '+16175550101', 'work': 'Yes '})
    assert result['status'] == 'dry_run_filled'
    assert [r['value'] for r in result['readback']] == ['+16175550101', ['Yes ']]


def test_hosted_ashby_verifies_local_file_and_named_survey_choice(dry_run):
    survey = FormField(id='choice', name='_systemfield_eeoc_gender', label='Gender', survey=True,
                       type='single_select', raw_type='ValueSelect', required=False,
                       options=[dict(value='decline', label='Decline'), dict(value='other', label='Other')])
    markup = """
        <input type=file id=resume required onchange="this.value='';document.body.append('Upload failed')">
        <div data-field-path="_systemfield_eeoc_gender">
          <label><input type=radio name=choice>Other</label>
          <label><input type=radio name=choice>Decline</label>
        </div>"""
    result = dry_run('ashby', markup, [RESUME, survey], {'resume': 'resume', 'choice': 'decline'},
                     'https://jobs.ashbyhq.com/example/1/application')
    assert result['status'] == 'dry_run_filled'
    attachment, choice = result['readback']
    assert attachment['sha256'] and attachment['value'] == ['dry-run-resume.pdf']
    assert choice['value'] == ['decline']


@pytest.mark.parametrize('source', ['job_answer', 'standing rule'])
def test_approved_ashby_custom_survey_reads_back_opaque_values_and_skips_optional_blanks(dry_run, source):
    age = FormField(id='age', name='age', label='Age', survey=True, required=False,
                    type='single_select', raw_type='ValueSelect',
                    options=[dict(value='age_30_to_39', label='30-39'), dict(value='other', label='Other')])
    groups = FormField(id='groups', name='groups', label='Communities', survey=True, required=False,
                       type='multi_select', raw_type='MultiValueSelect',
                       options=[dict(value='other', label='Other'), dict(value='skip', label='Prefer not to answer')])
    blank = age.model_copy(update={'id': 'other', 'name': 'other'})
    markup = """
        <label><input type=radio name=age>Other</label>
        <label><input type=radio name=age>30-39</label>
        <label><input type=checkbox name=groups>Other</label>
        <label><input type=checkbox name=groups>Prefer not to answer</label>
        <label><input type=radio name=other>Other</label>"""
    result = dry_run('ashby', markup, [age, groups, blank], {'age': 'age_30_to_39', 'groups': ['skip']},
                     sources={'groups': 'review draft', 'age': source})
    assert result['status'] == 'dry_run_filled'
    assert [(r['status'], r['value']) for r in result['readback']] == [
        ('filled', ['age_30_to_39']), ('filled', ['skip']), ('intentionally blank', [])]


@pytest.mark.parametrize('required, value, checked', [(True, None, ''), (False, None, 'checked'), (False, 'skip', '')])
def test_ashby_survey_rejects_required_blanks_and_different_answers(dry_run, required, value, checked):
    field = FormField(id='group', name='group', label='Group', survey=True, required=required,
                      type='single_select', raw_type='ValueSelect',
                      options=[dict(value='other', label='Other'), dict(value='skip', label='Decline')])
    markup = f"""
        <label><input type=radio name=group {checked}>Other</label>
        <label><input type=radio name=group onchange="document.querySelector('input').checked=true">Decline</label>"""
    result = dry_run('ashby', markup, [field], {'group': value} if value else {})
    assert result['status'] == 'needs_manual'
    assert result['readback'][0]['status'] == ('blank' if required else 'mismatch')


@pytest.mark.parametrize('host', ['jobs.lever.co', 'jobs.eu.lever.co'])
def test_lever_dry_run_checks_the_file_without_triggering_parsing(dry_run, host):
    markup = """
        <input type=file name=resume required onchange="this.value='';document.body.append('Upload failed')">
        <div class="resume-upload-success" hidden>Parsed</div>"""
    result = dry_run('lever', markup, [RESUME], {'resume': 'resume'}, f'https://{host}/example/1/apply')
    assert result['status'] == 'dry_run_filled'
    assert result['readback'][0]['sha256']
    assert result['readback'][0]['value'] == ['dry-run-resume.pdf']


@pytest.mark.parametrize('message', ['dry-run-resume.pdf failed to upload', "Couldn’t auto-read resume."])
def test_upload_error_beats_retained_file_and_matching_hash(dry_run, message):
    markup = f"""<input type="file" id="resume"><div data-state="pending"></div>
        <script>
        resume.onchange=()=>setTimeout(()=>{{
            const status=document.querySelector('div');
            status.innerText="{message}";
            status.removeAttribute('data-state');
        }}, 150)
        </script>"""
    result = dry_run('lever', markup, [RESUME], {'resume': 'resume'})
    assert result['status'] == 'needs_manual' and 'upload' in result['reason']
    assert result['readback'][0]['status'] == 'upload unverified'
    assert result['readback'][0]['sha256']


@pytest.mark.parametrize('required', [True, False])
def test_blank_survey_never_waives_a_required_field(dry_run, required):
    fields = [
        FormField(id='resume_text', name='resume_text', label='Resume', type='textarea',
                  raw_type='textarea', required=True, alternative_group='resume'),
        RESUME,
        FormField(id='gender', name='gender', label='Gender', type='single_select',
                  raw_type='select', required=required, survey=True),
    ]
    result = dry_run('greenhouse', '<input type="file" id="resume">', fields, {'resume': 'resume'})
    assert result['status'] == ('needs_manual' if required else 'dry_run_filled')
    assert [row['status'] for row in result['readback']] == [
        'intentionally blank', 'filled', 'blank' if required else 'intentionally blank']


@pytest.mark.parametrize('required', [True, False])
def test_reconcile_preserves_approved_uploads_only(required):
    name = FormField(id='name', name='name', label='Name', type='text', raw_type='text', required=True)
    form = ApplicationForm(ats='lever', board='example', job_id='1', title='Engineer',
                           apply_url='https://example.invalid/apply', source_url='',
                           fields=[name, RESUME.model_copy(update={'required': required})])
    answers = {'name': {'value': 'Sam'}, 'resume': {'value': 'resume'}}
    fresh = form.model_copy(update={'fields': [name]})
    assert reconcile_form(form, fresh, answers) is None
    assert reconcile_form(form, form, answers) == (form, answers, False)
    upload_only = form.model_copy(update={'fields': form.fields[1:]})
    assert reconcile_form(form, upload_only, answers) == (upload_only, {'resume': answers['resume']}, False)
    answers['resume']['value'] = None
    assert reconcile_form(form, fresh, answers) == (fresh, {'name': answers['name']}, False)


def test_late_upload_removal_blocks_click(tmp_path, monkeypatch):
    form = ApplicationForm(ats='greenhouse', board='example', job_id='1', title='Engineer',
                           apply_url='https://example.invalid/apply', source_url='', fields=[RESUME])
    draft = Draft(answers={'resume': {'value': 'resume'}}, **coverage(form.fields, {'resume'}))
    context = MagicMock(pages=[])
    page = context.new_page.return_value
    page.url = form.apply_url
    page.goto.return_value.status = 200
    page.evaluate.return_value = False
    button = MagicMock()
    button.count.return_value = 1
    other = MagicMock()
    other.count.return_value = 0
    other.inner_text.return_value = ''
    page.locator.side_effect = lambda selector: button if selector.startswith('form button') else other
    rows = [dict(id='resume', raw_value=['resume.pdf'], sha256='digest')]
    page.wait_for_timeout.side_effect = lambda ms: rows.clear()
    monkeypatch.setattr(deck_browser, 'sync_playwright', MagicMock())
    monkeypatch.setattr(deck_browser, 'open_browser', lambda *a, **kw: (None, context))
    monkeypatch.setattr(deck_browser, 'submit_enabled', lambda: True)
    monkeypatch.setattr(deck_browser, 'fill_fields', lambda *a, **kw: {'verified_values': {'resume': ['resume.pdf']}})
    monkeypatch.setattr(deck_browser, 'readback', lambda *a: rows)
    monkeypatch.setattr(deck_browser, 'has_invalid_controls', lambda *a: False)
    button.click.side_effect = lambda **kw: pytest.fail('Clicked after upload disappeared')
    result = deck_browser.fill_approved(form, draft, {}, {'resume': 'digest'}, 'Example',
                                        tmp_path/'proof.png', authorized=True)
    assert result['status'] == 'needs_manual' and not result['submit_clicked']
    assert 'upload' in result['reason']


def test_greenhouse_renders_ethnicity_before_conditional_race(dry_run):
    race = FormField(id='race', name='race', label='Race', type='single_select', survey=True,
                     required=False, raw_type='select', options=[dict(value='3', label='Decline To Self Identify')])
    markup = """
        <input type="file" id="resume">
        <input id="hispanic_ethnicity" role="combobox" aria-controls="choices" readonly value="Yes">
        <div id="choices" role="listbox">
          <div role="option" onclick="document.getElementById('hispanic_ethnicity').value=this.textContent">Decline To Self Identify</div>
        </div>
    """
    result = dry_run('greenhouse', markup, [RESUME, race], {'resume': 'resume'})
    assert result['status'] == 'dry_run_filled'
    rows = {r['id']: r for r in result['readback']}
    assert rows['hispanic_ethnicity']['value'] == 'Decline To Self Identify'
    assert rows['race']['status'] == 'intentionally blank'


@pytest.mark.parametrize('value', ['1', ''])
def test_greenhouse_changed_decline_label_blocks_review(dry_run, value):
    gender = FormField(id='gender', name='gender', label='Gender', type='single_select',
                       raw_type='multi_value_single_select', required=False, survey=True,
                       options=[dict(value='1', label='Decline to self-identify')] if value else [])
    markup = f'<select name="gender"><option value="{value}" selected>Male</option></select>'
    result = dry_run('greenhouse', markup, [gender], {})
    assert result['status'] == 'needs_manual'
    assert result['readback'][0]['status'] != 'filled'

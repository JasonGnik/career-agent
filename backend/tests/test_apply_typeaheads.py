"""Synthetic directory responses and hosted form widgets."""
import httpx
import pytest
from playwright.sync_api import sync_playwright

from career_agent.ats_drafting import Answer
from career_agent.ats_education import education_match, prepare_education
from career_agent.ats_filler import _read, _set, has_invalid_controls
from career_agent.ats_schema import ApplicationForm, FormField, Option, parse_posting


def education_field(key):
    return FormField(id=key+'--0', name=key, type='text', label=key, raw_type='combobox',
                     required=True, section='Education')


def test_approved_checkbox_group_survives_dependent_field_refresh():
    from career_agent.ats_drafting import Draft
    from career_agent.ats_filler import fill_fields, readback

    group = FormField(id='skills[]', name='skills[]', label='Skills', required=True,
                      type='multi_select', raw_type='multi_value_multi_select',
                      options=[Option(value='sql', label='SQL'), Option(value='go', label='Go')])
    consent = FormField(id='consent', name='consent', label='Consent', required=True,
                        type='multi_select', raw_type='checkbox', options=[Option(value='1', label='I consent')])
    role = FormField(id='role', name='role', label='Role', required=True, type='text', raw_type='input_text')
    form = ApplicationForm(ats='greenhouse', board='sample', job_id='1', title='Engineer',
                           apply_url='about:blank', source_url='', fields=[group, role, consent])
    answers = {group.id: Answer(value=['sql']), role.id: Answer(value='Engineer'), consent.id: Answer(value=['1'])}
    draft = Draft(answers=answers, required_fields=3, answered_required=3, field_coverage=1)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_content("""<form><div id="skills"><input type="checkbox" name="skills[]" value="sql"
          onchange="this.form.consent.checked=false">
          <input type="checkbox" name="skills[]" value="go"></div>
          <input name="role" oninput="skills.innerHTML=skills.innerHTML">
          <input type="checkbox" name="consent" value="1"></form>""")
        report = fill_fields(page, form, draft, {})
        assert not report['failures']
        observed = {row['id']: row['raw_value'] for row in readback(page, form)}
        assert observed == {group.id: ['sql'], role.id: 'Engineer', consent.id: ['1']}
        browser.close()


def test_greenhouse_checkbox_group_requires_an_approved_option():
    field = FormField(id='question_2[]', name='question_2[]', label='Source', required=True,
                      type='multi_select', raw_type='multi_value_multi_select',
                      options=[Option(value='1', label='Job Board'), Option(value='2', label='Billboard')])
    form = ApplicationForm(ats='greenhouse', board='demo', job_id='1', title='Engineer',
                           apply_url='', source_url='', fields=[field])
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_content("""<form><input type="checkbox" name="question_2[]" value="1" required>
          <input type="checkbox" name="question_2[]" value="2" required><input id="other"></form>""")
        controls = page.locator('input[type=checkbox]')
        assert has_invalid_controls(page, form, {})
        observed = _set(page, controls, 'checkbox', field, ['1'])
        assert observed == ['1']
        assert not has_invalid_controls(page, form, {field.id: observed})
        assert has_invalid_controls(page, form, {field.id: ['2']})
        page.locator('#other').evaluate('(e) => {e.required = true}')
        assert has_invalid_controls(page, form, {field.id: observed})
        browser.close()


@pytest.mark.parametrize('options,expected', [
    (['Pennsylvania State University - Harrisburg','Pennsylvania State University - University Park'],
     'Pennsylvania State University - University Park'),
    (['Pennsylvania State University'],'Pennsylvania State University'),
    (['Penn State University'],'Penn State University'),
    (['Pennsylvania State University - Harrisburg','Ohio State University'],None)])
def test_penn_state_aliases_and_campus(options,expected):
    assert education_match('Pennsylvania State University, UP',options) == expected


def test_discipline_uses_major_and_searches_shorter_employer_name():
    from career_agent.ats_education import main_label, search_terms
    value = 'Bachelor of Science in Management Information Systems, Minor in Economics'
    assert main_label(value) == 'Management Information Systems'
    assert 'Information Systems' in search_terms(value)
    for label in ['Management Information Systems','Management Information Systems (MIS)','Information Systems']:
        assert education_match(value, ['Economics',label]) == label
    assert education_match(value,['Business Management','Political Science']) is None


def test_prepare_matches_education_and_surfaces_absent_options():
    school = education_field('school')
    field = education_field('discipline')
    answers = {school.id:Answer(value='Example University North-Campus'),
               field.id:Answer(value='Data Science, Minor in Statistics')}
    posting = parse_posting('https://job-boards.greenhouse.io/example/jobs/1')
    def handle(req):
        assert req.method == 'GET' and req.url.host == 'boards.greenhouse.io'
        labels = ['Example University - North Campus'] if req.url.path.endswith('/schools') else []
        return httpx.Response(200,json={'items':[{'text':s} for s in labels]})
    prepare_education(posting,[school,field],answers,httpx.MockTransport(handle))
    assert answers[school.id].value == 'Example University - North Campus'
    assert answers[field.id].value is None and answers[field.id].needs_review
    assert education_match('Data Science, Minor in Statistics',['Applied Data Science']) == 'Applied Data Science'
    assert education_match('Example University',['Example University South','Example University North']) is None
    answers[field.id].value = 'Unlisted'
    def other(req):
        labels = [{'text':'Other'}] if req.url.params['term'] == 'Other' else []
        return httpx.Response(200,json={'items':labels})
    prepare_education(posting,[field],answers,httpx.MockTransport(other))
    assert answers[field.id].value == 'Other' and answers[field.id].needs_review


def test_remote_option_must_be_clicked_and_survive_readback():
    field = education_field('discipline')
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_content("""<div class="select__control"><span class="select__single-value"></span>
          <input role="combobox" aria-expanded="false" aria-controls="results" onclick="this.setAttribute('aria-expanded','true')">
          </div><div role="listbox" id="results"></div>
          <script>const input=document.querySelector('input');
          input.oninput=()=>setTimeout(()=>{if(input.value==='Computer Science'){
          results.innerHTML='<div role="option">Computer Science</div>'}},100);
          results.onclick=e=>{document.querySelector('span').textContent=e.target.textContent;input.value='';};</script>""")
        control = page.get_by_role('combobox')
        assert _set(page,control,'text',field,'Computer Science, Minor in Economics') == 'Computer Science'
        assert _read(control,'text',field) == 'Computer Science'
        page.locator('span').evaluate("e=>e.remove()")
        control.fill('Computer Science')
        assert _read(control,'text',field) == ''
        browser.close()


@pytest.mark.parametrize('hidden',[True,False])
def test_lever_location_selects_qualified_city_and_verifies_hidden_record(hidden):
    field = FormField(id='location',name='location',label='Current location',type='location',raw_type='text',required=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        markup = """<div class="application-field"><input class="location-input" name="location">
          <div class="dropdown-results"></div>"""
        page.set_content(markup + ('<input type="hidden" name="selectedLocation">' if hidden else '') + """</div>
          <script>const city=document.querySelector('[name=location]'),menu=document.querySelector('.dropdown-results'),
          record=document.querySelector('[name=selectedLocation]');
          city.onkeyup=()=>{if(city.value==='Chicago')setTimeout(()=>{
            menu.innerHTML='<div>West Chicago, IL, USA</div><div>Chicago, BLZ</div><div>Chicago, IL, USA</div>'
          },80)};
          menu.onclick=e=>{city.value=e.target.textContent;menu.replaceChildren();
            if(record)record.value=JSON.stringify({name:city.value,id:'sample-place'})};
          </script>""")
        control = page.locator('[name=location]')
        assert _set(page,control,'text',field,'Chicago, Illinois') == 'Chicago, IL, USA'
        assert _read(control,'text',field) == 'Chicago, IL, USA'
        if hidden:
            record = page.locator('[name=selectedLocation]')
            for invalid in ('{}','not JSON','{"name":"Chicago, IL, USA","id":"changed"}',
                            '{"name":"Chicago, BLZ","id":"sample-place"}'):
                record.evaluate('(e,v)=>e.value=v',invalid)
                assert not _read(control,'text',field)
        browser.close()


def test_school_campus_initials_ignore_department_and_fail_closed_on_ambiguity():
    value = 'Example University, NC | Faculty of Arts'
    assert education_match(value, ['Example University - South', 'Example University - North Campus']) == 'Example University - North Campus'
    assert education_match(value, ['Example University - North Campus', 'Example University - New City']) is None
    assert education_match(value, ['Example University - South']) is None


def test_directory_miss_retains_candidate_school_for_review():
    school = education_field('school')
    answers = {school.id: Answer(value='Example University', source='profile.education')}
    posting = parse_posting('https://job-boards.greenhouse.io/example/jobs/1')
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={'items': [{'text': 'Other'}]}))
    prepare_education(posting, [school], answers, transport)
    assert answers[school.id].value == 'Example University' and answers[school.id].needs_review


def test_moving_checkbox_changes_only_the_approved_selection():
    field = FormField(id='skills', name='skills', label='Skills', required=True, type='multi_select',
                      raw_type='multi_value_multi_select', options=[Option(value='sql', label='SQL'),
                                                                   Option(value='go', label='Go')])
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_content("""<style>@keyframes move {to { transform: translateX(200px) }}
          input { animation: move 1s linear infinite alternate }</style>
          <input name="skills" type="checkbox" value="sql" onchange="changes++">
          <input name="skills" type="checkbox" value="go" disabled>
          <script>window.changes=0</script>""")
        boxes = page.locator('input')
        for _ in range(2):
            assert _set(page, boxes, 'checkbox', field, ['sql']) == ['sql']
        assert page.evaluate('changes') == 1
        assert not boxes.last.is_checked()
        browser.close()

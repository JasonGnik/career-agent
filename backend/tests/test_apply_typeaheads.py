"""Synthetic directory responses and hosted form widgets."""
import httpx
import pytest
from playwright.sync_api import sync_playwright

from career_agent.ats_drafting import Answer
from career_agent.ats_education import education_match, prepare_education
from career_agent.ats_filler import _read, _set
from career_agent.ats_schema import FormField, parse_posting


def education_field(key):
    return FormField(id=key+'--0', name=key, type='text', label=key, raw_type='combobox',
                     required=True, section='Education')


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

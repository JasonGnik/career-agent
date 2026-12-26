from career_agent.ats_schema import ApplicationForm, FormField, reviewed_form
from career_agent.deck_greenhouse import supplement, hosted_answer
from career_agent.deck_offline import fixture_schema
from career_agent.ats_schema import parse_posting
from types import SimpleNamespace


def test_redirected_greenhouse_board_uses_its_embedded_form(tmp_path, monkeypatch):
    import httpx
    from career_agent import deck_browser
    from career_agent.ats_drafting import Draft
    from career_agent.deck_freshness import check_card
    from career_agent.deck_greenhouse import read_deck_form

    posting = parse_posting('https://job-boards.greenhouse.io/example/jobs/123')
    embed = 'https://job-boards.greenhouse.io/embed/job_app?for=example&token=123'
    markup = ('<form id="application-form"><input id="email" type="email" required>'
              '<label for="start">First available date</label><input id="start" type="date" required></form>')
    responses = {
        posting.source_url: httpx.Response(200, json={
            'id': 123, 'title': 'Analyst', 'questions': [{
                'label': 'Email', 'required': True, 'fields': [{'name': 'email', 'type': 'input_text'}],
            }],
        }),
        posting.apply_url: httpx.Response(302, headers={'Location': 'https://employer.example/jobs/123'}),
        embed: httpx.Response(200, text=markup),
    }

    def transport(request):
        assert request.method == 'GET'
        return responses[str(request.url)]

    form = read_deck_form(posting, transport=httpx.MockTransport(transport))
    assert form.apply_url == posting.apply_url
    assert [(field.id, field.required) for field in form.fields] == [('email', True), ('start', True)]
    persisted = ApplicationForm.model_validate_json(form.model_dump_json())

    def open_browser(pw, *, live, proxy=None):
        assert not live
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(service_workers='block')

        def serve(route):
            assert route.request.method == 'GET' and route.request.url == embed
            route.fulfill(content_type='text/html', body=markup)

        context.on('page', lambda page: page.route('**/*', serve))
        return browser, context

    monkeypatch.delenv('CAREER_ALLOW_SUBMIT', raising=False)
    monkeypatch.setattr(deck_browser, 'open_browser', open_browser)
    draft = Draft(answers={'email': {'value': 'candidate@example.test'}, 'start': {'value': '2030-01-15'}},
                  answered_required=2, required_fields=2, field_coverage=1)
    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        assert check_card(client, {'job': {'employer_url': posting.apply_url}, 'form': persisted.model_dump(),
                                   'answers': draft.model_dump()['answers']}) == ('unchanged', {})
    result = deck_browser.fill_approved(persisted, draft, {}, {}, 'Example', tmp_path / 'dry-run.png')
    assert result['status'] == 'dry_run_filled', result
    assert not result['submit_clicked']
    assert [row['value'] for row in result['readback']] == ['candidate@example.test', '2030-01-15']


def test_fresh_ashby_selectors_keep_answer_identity_and_detect_question_changes():
    def schema(prefix):
        fields = [FormField(id=k, name=k, control_id=prefix + '_' + k, type='text', raw_type='String',
                            label='Name', required=True) for k in ['_systemfield_name']]
        return ApplicationForm(ats='ashby', board='fiction', job_id='sample', title='Analyst',
                               apply_url='https://example.invalid', source_url='', fields=fields)
    old = schema('11111111-1111-1111-1111-111111111111')
    new = schema('22222222-2222-2222-2222-222222222222')
    assert reviewed_form(old, new).fields[0].control_id == new.fields[0].control_id
    new.fields[0].label = 'Reference name'
    assert reviewed_form(old, new) is None


def test_hosted_education_and_country_are_reviewed_before_accept():
    form = fixture_schema(parse_posting('https://job-boards.greenhouse.io/example/jobs/1'))
    markup = """<form id="application-form"><input id="phone"><label for="country">Country*</label>
        <input id="country" role="combobox" aria-required="true"><label for="school--0">School*</label>
        <input id="school--0" role="combobox" aria-required="true">
        <input id="degree--0" required role="combobox"><input id="discipline--0" role="combobox">
        <input id="end-year--0"><input id="secret" type=hidden required></form><div class="grecaptcha-badge"></div>"""
    hosted = supplement(form, markup)
    fields = {f.id:f for f in hosted.fields}
    assert hosted.risk_flags and 'secret' not in fields
    assert fields['school--0'].required and fields['country'].required
    facts = [dict(key='education.example.' + key, value=value, id=key, quote=value)
             for key,value in [('school','Example College'), ('degree','Bachelor of Science in Mathematics'),
                               ('dates','2014–2018')]]
    assert [hosted_answer(fields[k+'--0'], {}, facts).value for k in ('school','degree','discipline','end-year')] == [
        'Example College', "Bachelor's Degree", 'Mathematics', '2018']
    assert hosted_answer(fields['school--0'], {}, []).needs_review
    profile = dict(phone='+1 202-555-0147', work_authorization={'United States':True})
    assert hosted_answer(fields['country'], profile, []).value == 'United States'
    assert hosted_answer(fields['country'], {}, []).value is None
    profile['phone'] = '+1 416-555-0147'
    assert hosted_answer(fields['country'], profile, []).value is None


def test_formatted_phone_and_option_labels_still_verify_exact_answers():
    from career_agent.ats_filler import equivalent
    from career_agent.ats_schema import Option
    field = FormField(id='phone',type='phone',name='phone',label='Phone',required=True,raw_type='tel')
    assert equivalent(field, '(202) 555-0147', '2025550147')
    assert not equivalent(field, '(202) 555-0148', '2025550147')
    field = field.model_copy(update=dict(type='single_select', options=[Option(value='0',label='No')]))
    assert equivalent(field, '0', 'No')
    assert not equivalent(field, '0', 'Yes')


def test_greenhouse_board_location_binds_to_the_hosted_city_picker():
    from playwright.sync_api import sync_playwright
    from career_agent.apply_deck import normalize_prepared_card
    from career_agent.ats_drafting import Draft
    from career_agent.ats_filler import fill_fields, readback
    from career_agent.deck_greenhouse import normalize_hosted_form

    form = fixture_schema(parse_posting('https://job-boards.greenhouse.io/example/jobs/1'))
    location = FormField(id='location', name='location', label='Location', type='location',
                         raw_type='input_text', section='location_questions', required=True)
    form.fields = [location]
    markup = """<input name="location" id="outside-location"><form id="application-form">
        <div class="select__control"><span class="select__single-value"></span>
        <label for="candidate-location">Location (City)*</label>
        <style>
          @keyframes slide { to { transform: translateX(80px) } }
          .select__input,.select__option { animation: slide 10s infinite linear }
        </style>
        <input id="candidate-location" class="select__input" role="combobox" aria-required="true" aria-controls="cities">
        <div role="listbox" id="cities" hidden><div role="option" class="select__option">Chicago, Illinois, United States</div>
          <div role="option">Chicago Heights, Illinois, United States</div></div></div></form>
        <script>
        const input=document.querySelector('#candidate-location'), list=document.querySelector('[role=listbox]');
        input.onkeydown=e=>{if(e.key==='ArrowDown')input.setAttribute('aria-expanded','true')};
        input.oninput=()=>{list.hidden=!input.value};
        list.onclick=e=>{document.querySelector('span').textContent=e.target.textContent; list.hidden=true};
        </script>"""
    hosted = supplement(form, markup)
    alias = FormField(id='candidate-location', name='candidate-location', control_id='candidate-location',
                      label='Location (City)', type='text', raw_type='combobox', section='Employer form', required=True)
    legacy = form.model_copy(update={'fields': [location, alias]})
    stale = normalize_hosted_form(legacy)
    assert hosted.fields == stale.fields == [location.model_copy(update={'control_id': 'candidate-location'})]
    optional = form.model_copy(update={'fields': [location.model_copy(update={'required': False})]})
    picker, = supplement(optional, markup.replace('aria-required="true"', '')).fields
    assert picker.id == 'location' and picker.control_id == 'candidate-location' and not picker.required
    card = {'form': legacy.model_dump(), 'answers': {'location': {'value': 'Springfield', 'source': 'profile.location'},
            alias.id: {'value': 'Chicago', 'source': 'job_answer'}}}
    normalize_prepared_card(card)
    assert card['answers'] == {'location': {'value': 'Chicago', 'source': 'job_answer'}}

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.route(hosted.apply_url, lambda route: route.fulfill(content_type='text/html', body=markup))
        page.goto(hosted.apply_url)
        draft = Draft(answers={'location': {'value': 'Chicago, IL, USA'}}, required_fields=1,
                      answered_required=1, field_coverage=1)
        assert fill_fields(page, hosted, draft, {})['missing_required'] == []
        assert [r['raw_value'] for r in readback(page, hosted)] == ['Chicago, Illinois, United States']
        assert page.locator('#outside-location').input_value() == ''
        browser.close()


def test_greenhouse_upload_error_overrides_browser_filelist(tmp_path):
    from playwright.sync_api import sync_playwright
    from career_agent.ats_filler import fill_fields, readback
    from career_agent.ats_drafting import Draft

    form = fixture_schema(parse_posting('https://job-boards.greenhouse.io/example/jobs/1'))
    path = tmp_path / 'fiction.pdf'
    path.write_bytes(b'%PDF-1.4\n')
    draft = Draft(answers={'resume':{'value':'resume'},'first':{}},
                  required_fields=1, answered_required=0, field_coverage=0)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.route('**/*', lambda route: route.fulfill(content_type='text/html', body="""
            <div class=file-upload data-allow-s3><input type=file id=resume>
            <div id=resume-error></div></div><script>
            fetch('/uncacheable_attributes/presigned_fields').then(r=>r.text());
            document.querySelector('input').onchange=()=>document.querySelector('#resume-error').textContent='Upload failed';
            </script>"""))
        page.goto(form.apply_url)
        report = fill_fields(page, form, draft, {'resume':path})
        assert 'resume' in report['failures'] and not report['filled_fields']
        assert page.locator('#resume').evaluate('e=>e.files.length') == 1
        assert readback(page, form)[0]['raw_value'] == []
        browser.close()


def test_react_select_scopes_identical_options_and_reads_each_label():
    from playwright.sync_api import sync_playwright
    from career_agent.ats_drafting import Draft
    from career_agent.ats_filler import fill_fields, readback
    from career_agent.ats_schema import Option
    form = fixture_schema(parse_posting('https://job-boards.greenhouse.io/example/jobs/1'))
    options = [Option(label='Yes',value='1'),Option(label='No',value='0')]
    form.fields = [FormField(id=k,name=k,label=k,type='single_select',raw_type='multi_value_single_select',
                             options=options,required=True) for k in ['travel','sponsorship']]
    markup = '''<style>
       @keyframes slide { to { transform: translateX(100px) } }
       .select__option, .select__input { animation: slide 10s infinite linear }
    </style>''' + ''.join(f"""<div class="select__control"><span class="select__single-value"></span>
        <input id="{k}" class="select__input" readonly role="combobox" aria-expanded="false" aria-controls="{k}-options">
        <div id="{k}-options" role="listbox" hidden><div role="option" class="select__option">Yes</div>
        <div role="option">No</div></div></div>""" for k in ('travel','sponsorship'))
    markup += """<script>document.querySelectorAll('.select__control').forEach(group=>{
        const menu=group.querySelector('[role=listbox]');
        const input=group.querySelector('input');
        let ready=input.id!=='travel';
        input.onkeydown=e=>{
            if(!ready){ready=true;return}
            if(e.key==='ArrowDown'){menu.hidden=false;input.setAttribute('aria-expanded','true')}
        };
        menu.onclick=e=>{
            menu.hidden=true;
            input.setAttribute('aria-expanded','false');
            setTimeout(()=>group.querySelector('span').textContent=e.target.textContent,150);
        };
    })</script>"""
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.route('**/*',lambda r:r.fulfill(content_type='text/html',body=markup))
        page.goto(form.apply_url)
        draft = Draft(answers={'travel':{'value':'1'},'sponsorship':{'value':'0'}},required_fields=2,
                      answered_required=2,field_coverage=1)
        assert fill_fields(page,form,draft,{})['missing_required'] == []
        assert [r['raw_value'] for r in readback(page,form)] == ['Yes','No']
        page.locator('#travel-options .select__option').evaluate("e=>e.setAttribute('aria-disabled','true')")
        page.locator('#travel').evaluate("input=>input.parentElement.querySelector('span').textContent=''")
        assert 'travel' in fill_fields(page,form,draft,{})['failures']
        assert [r['raw_value'] for r in readback(page,form)] == ['', 'No']
        page.locator('#travel').evaluate('''input=>{
            input.readOnly=false;
            input.parentElement.querySelector('span').remove();
        }''')
        page.locator('#travel').fill('Yes')
        assert [r['raw_value'] for r in readback(page,form)] == ['', 'No']
        browser.close()


def test_only_greenhouse_attachment_bucket_accepts_native_multipart_post():
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from career_agent.ats_filler import prepare_route
    employer = 'https://job-boards.greenhouse.io/example/jobs/1'
    bucket = 'https://grnhse-prod-jben-us-east-1.s3.amazonaws.com/'
    for url, origin, mime, allowed in [
        (bucket,employer,'multipart/form-data; boundary=example',True),
        (bucket+'applications',employer,'multipart/form-data; boundary=example',False),
        (employer,employer,'multipart/form-data; boundary=example',False),
        (bucket,employer,'application/json',False),
        (bucket,'https://example.invalid/jobs/1','multipart/form-data; boundary=example',False)]:
        route = MagicMock()
        route.request = SimpleNamespace(method='POST',url=url,headers={'content-type':mime},
                                        is_navigation_request=lambda:False)
        prepare_route(route, origin)
        assert route.continue_.called == allowed and route.abort.called != allowed


def test_template_letter_text_twin_is_treated_as_redundant_alternative():
    from career_agent.deck_browser import LETTER_REASONS
    assert {'Candidate cover letter template.', 'Candidate template with selected proof point.',
            'Generated cover letter.', 'Reviewed letter.'} <= set(LETTER_REASONS)


def test_live_browser_mode_uses_persistent_profile_and_optional_display(tmp_path, monkeypatch):
    from career_agent.deck_browser import browser_mode, profile_dir
    monkeypatch.setenv('CAREER_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('CAREER_BROWSER_HEADED', '1')
    monkeypatch.delenv('DISPLAY', raising=False)
    assert profile_dir() == tmp_path / 'browser-profile'
    assert browser_mode(live=True) == {'headed': False, 'persistent_profile': True}
    monkeypatch.setenv('DISPLAY', ':99')
    assert browser_mode(live=True)['headed'] is True
    assert browser_mode(live=False) == {'headed': False, 'persistent_profile': False}
    monkeypatch.setenv('CAREER_BROWSER_PROFILE', '0')
    assert profile_dir() is None


def test_ashby_multiple_forms_submit_is_a_submit_destination():
    from career_agent.deck_browser import submit_destination
    posting = parse_posting('https://jobs.ashbyhq.com/acme/00000000-0000-0000-0000-000000000001/application')
    form = fixture_schema(posting).model_copy(update={'ats': 'ashby'})
    for op, expected in [('ApiSubmitMultipleFormsAction', True), ('ApiSubmitSingleApplicationFormAction', True),
                         ('ApiSetFormValue', False)]:
        req = SimpleNamespace(url='https://jobs.ashbyhq.com/api/non-user-graphql', method='POST',
                              post_data_json={'operationName': op})
        assert submit_destination(req, form) is expected


def test_greenhouse_job_boards_form_posts_to_boards_host():
    from career_agent.deck_browser import submit_destination
    form = fixture_schema(parse_posting('https://job-boards.greenhouse.io/acme/jobs/1'))
    def req(url, method='POST'):
        return SimpleNamespace(url=url, method=method, post_data_json=None)
    assert submit_destination(req('https://boards.greenhouse.io/acme/jobs/1'), form)
    assert submit_destination(req('https://job-boards.greenhouse.io/acme/jobs/1'), form)
    assert not submit_destination(req('https://boards.greenhouse.io/other/jobs/1'), form)
    assert not submit_destination(req('https://evil.example/acme/jobs/1'), form)
    lever = SimpleNamespace(ats='lever', apply_url='https://jobs.lever.co/acme/1/apply')
    assert not submit_destination(req('https://boards.greenhouse.io/acme/1/apply'), lever)


def test_embedded_greenhouse_reaches_its_own_submit_control(tmp_path, monkeypatch):
    from playwright.sync_api import Locator

    from career_agent import deck_browser
    from career_agent.ats_drafting import Draft

    posting = parse_posting('https://job-boards.greenhouse.io/example/jobs/123')
    form = fixture_schema(posting)
    form.fields = form.fields[:1]
    form.greenhouse_embedded = True
    draft = Draft(answers={'first': {'value': 'Example'}},
                  answered_required=1, required_fields=1, field_coverage=1)
    requests = []
    reached = []
    markup = """<form><button type="submit">Search jobs</button></form>
        <form id="application-form"><input id="first" required>
        <button type="submit">Submit application</button></form>"""

    def open_browser(pw, *, live, proxy=None):
        assert live
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(service_workers='block')

        def serve(route):
            requests.append((route.request.method, route.request.url))
            assert requests[-1] == ('GET', form.browser_url)
            route.fulfill(content_type='text/html', body=markup)

        context.on('page', lambda page: page.route('**/*', serve))
        return browser, context

    def stop_at_click(button, **kwargs):
        reached.append(button.evaluate("""button => ({
            form: button.form.id, text: button.textContent, url: location.href,
            first: document.querySelector('#first').value
        })"""))
        raise ValueError('Verification stopped before the click.')

    monkeypatch.delenv('CAREER_ALLOW_SUBMIT', raising=False)
    monkeypatch.setattr(deck_browser, 'submit_enabled', lambda: True)
    monkeypatch.setattr(deck_browser, 'open_browser', open_browser)
    monkeypatch.setattr(Locator, 'click', stop_at_click)
    result = deck_browser.fill_approved(form, draft, {}, {}, 'Example', tmp_path / 'embedded.png',
                                        authorized=True)
    assert result['reason'] == 'Verification stopped before the click.', result
    assert not result['submit_clicked']
    assert reached == [{'form': 'application-form', 'text': 'Submit application',
                        'url': form.browser_url, 'first': 'Example'}]
    assert requests == [('GET', form.browser_url)]

    for url, allowed in [
        ('https://boards.greenhouse.io/embed/example/jobs/123', True),
        ('https://boards.greenhouse.io/embed/example/jobs/124', False),
        ('https://boards.greenhouse.io/embed/other/jobs/123', False),
        ('https://employer.example/embed/example/jobs/123', False),
    ]:
        assert deck_browser.submit_destination(SimpleNamespace(method='POST', url=url), form) is allowed
    receipt = 'https://job-boards.greenhouse.io/embed/job_app/confirmation?for=example&token=123'
    assert deck_browser.submission_confirmed(form, 'Thanks for applying', 'Example', receipt)
    assert not deck_browser.submission_confirmed(form, 'Thanks for applying', 'Example', receipt.replace('123', '124'))
    assert not deck_browser.submission_confirmed(form, 'Please enter your security code', 'Example', receipt)


def test_directory_name_conflicting_with_the_board_and_posting():
    from career_agent.apply_deck import reconcile_employer

    letter = 'Dear Example Education hiring team,'
    card = {'job': {'company': 'Example Education',
                    'description': 'At EXAMPLE, we build bridges. EXAMPLE is hiring engineers.'},
            'letter': letter, 'form': {'board': 'example'},
            'answers': {'letter': {'source': 'letter template', 'reason': '', 'value': letter}}}
    reconcile_employer(card)
    assert card['job']['company'] == 'EXAMPLE'
    assert card['letter'] == card['answers']['letter']['value'] == 'Dear EXAMPLE hiring team,'
    card['job']['company'] = 'Example Construction'
    card['job']['description'] += ' Example Construction is an equal opportunity employer.'
    reconcile_employer(card)
    assert card['job']['company'] == 'Example Construction'

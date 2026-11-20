"""Local DOM fixtures; no network or paid model calls."""
from playwright.sync_api import sync_playwright
from career_agent.applying import OBSERVE,element_at,checked_state,uncheck_follow


def test_radio_verification_survives_replacement_and_shadow_dom():
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True);page=b.new_page()
        page.set_content('''<div id="shadow"></div><div><div><input type="radio" id="answer" aria-label="Question?" onchange="this.outerHTML=this.outerHTML.replace('type=', 'checked type=')"><label for="answer"></label></div>Yes</div>''')
        page.evaluate("document.querySelector('#shadow').attachShadow({mode:'open'}).innerHTML='<button>Hidden from light DOM</button>'")
        control=next(c for c in page.evaluate(OBSERVE)['controls'] if c['type']=='radio')
        old=element_at(page,control['index']);assert old.get_attribute('id')=='answer'
        old.click(force=True)
        assert checked_state(page,control)
        b.close()


def test_follow_uncheck_is_idempotent():
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True);page=b.new_page()
        page.set_content('<input type="checkbox" id="follow" checked aria-label="Follow Example"><label for="follow">Follow Example</label>')
        control=next(c for c in page.evaluate(OBSERVE)['controls'] if c['type']=='checkbox')
        uncheck_follow(page,control);uncheck_follow(page,control)
        assert not checked_state(page,control)
        b.close()


def test_upload_completion_polling_does_not_need_animation_frames():
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True);page=b.new_page()
        page.set_content('<dialog open>Uploading</dialog>')
        page.evaluate("window.requestAnimationFrame=()=>0; setTimeout(()=>document.querySelector('dialog').innerText='original.pdf Resume uploaded successfully',100)")
        page.wait_for_function("()=>document.body.innerText.includes('Resume uploaded successfully')",polling=50,timeout=2000)
        b.close()


def test_hidden_country_dialog_does_not_hide_employer_form():
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True);page=b.new_page()
        page.set_content('<div role="dialog" style="display:none">Country choices</div><input aria-label="First name"><button>Submit application</button>')
        observed=page.evaluate(OBSERVE)
        assert any(c['label']=='First name' for c in observed['controls'])
        assert 'Country choices' not in observed['text']
        b.close()


def test_identical_city_options_select_and_verify_same_city():
    from career_agent.applying import fill_combobox
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True);page=b.new_page()
        page.set_content('''<div class="select__control"><label for="city">Location (City)*</label><input id="city" role="combobox" aria-controls="choices"></div><div id="choices" role="listbox"><div role="option" onclick="document.querySelector('.select__control').insertAdjacentHTML('beforeend','<span class=select__single-value>Chicago, Illinois, United States</span>');document.querySelector('#choices').style.display='none'">Chicago, Illinois, United States</div><div role="option">Chicago, Illinois, United States</div></div>''')
        control=next(c for c in page.evaluate(OBSERVE)['controls'] if c.get('role')=='combobox')
        fill_combobox(page,control,'Chicago, Illinois, United States')
        assert page.locator('.select__single-value').inner_text()=='Chicago, Illinois, United States'
        b.close()


def test_attach_buttons_are_scoped_to_resume_or_cover_letter():
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True);page=b.new_page()
        page.set_content('<div><button>Attach</button><input id="resume" type="file"></div><div><button>Attach</button><input id="cover_letter" type="file"></div>')
        labels=[c['label'] for c in page.evaluate(OBSERVE)['controls']]
        assert labels==['Upload resume','Resume','Upload cover letter','Cover letter']
        b.close()


def test_country_compact_display_requires_matching_flag_and_code():
    import pytest
    from career_agent.applying import fill_combobox
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True);page=b.new_page()
        for flag, succeeds in [('us', True), ('ca', False)]:
            page.set_content('<div class="select__control"><input role="combobox" aria-label="Country" aria-controls="choices"></div><div id="choices"><div role="option"><i class="iti__flag iti__us"></i>United States +1</div></div>')
            page.evaluate("""flag=>document.querySelector('[role=option]').onclick=()=>{
                document.querySelector('.select__control').insertAdjacentHTML('beforeend',`<span class="select__single-value"><i class="iti__flag iti__${flag}"></i>+1</span>`);
                document.querySelector('#choices').style.display='none';
            }""", flag)
            control=next(c for c in page.evaluate(OBSERVE)['controls'] if c.get('role')=='combobox')
            if succeeds:
                fill_combobox(page,control,'United States','+1')
            else:
                with pytest.raises(ValueError,match='did not persist'):
                    fill_combobox(page,control,'United States','+1')
        b.close()


def test_observed_indices_survive_new_controls_inserted_before_field():
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True);page=b.new_page()
        page.set_content('<input aria-label="Email" value="test@example.com">')
        control=page.evaluate(OBSERVE)['controls'][0]
        page.evaluate("document.body.insertAdjacentHTML('afterbegin','<button>Autofill</button>')")
        assert element_at(page,control['index']).input_value()=='test@example.com'
        b.close()


def test_screening_options_are_read_without_selecting():
    from career_agent.applying import screening_options
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True);page=b.new_page()
        page.set_content('''<label for="choice">Which rollout stage?*</label><input id="choice" role="combobox" onfocus="document.querySelector('#choices').hidden=false" onkeydown="if(event.key==='Escape')document.querySelector('#choices').hidden=true"><div id="choices" hidden><div role="option">Go-live</div><div role="option">Ongoing adoption</div></div>''')
        observed=page.evaluate(OBSERVE)
        assert screening_options(page,observed,['Which rollout stage?*'])=={'Which rollout stage?*':['Go-live','Ongoing adoption']}
        assert page.locator('#choice').input_value()==''
        assert not page.locator('#choices').is_visible()
        b.close()


def test_final_readback_preserves_duplicates_and_select_labels():
    import pytest
    from career_agent.applying import read_field_values
    from career_agent.application_submission import validated_field_values
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True);page=b.new_page()
        page.set_content('<input aria-label="Email" value="one"><input aria-label="Email" value="two"><select aria-label="Years?"><option value="x" selected>Three</option></select><input type="checkbox" aria-label="Consent" checked>')
        fields=read_field_values(page,page.evaluate(OBSERVE))
        assert [f['value'] for f in fields[:3]]==['one','two','Three']
        assert fields[-1]['checked'] is True
        with pytest.raises(ValueError,match='Duplicate'): validated_field_values(fields,{},[])
        b.close()


def test_gem_visual_labels_are_read_without_guessing_from_position():
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True);page=b.new_page()
        page.route('https://jobs.gem.com/**',lambda route:route.fulfill(body='''<div><span class="bodyImportant-47">First name *</span><div><div><input type="text"></div></div></div>''',content_type='text/html'))
        page.goto('https://jobs.gem.com/example/job')
        assert page.evaluate(OBSERVE)['controls'][0]['label']=='First name *'
        b.close()


def test_job_alert_signup_is_not_an_application_form():
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True);page=b.new_page()
        page.set_content('<form><input aria-label="Alert email"><button>Send Me Jobs</button></form><form><input aria-label="Applicant email"><button>Submit Application</button></form>')
        labels=[c['label'] for c in page.evaluate(OBSERVE)['controls']]
        assert 'Alert email' not in labels and 'Send Me Jobs' not in labels
        assert 'Applicant email' in labels and 'Submit Application' in labels
        b.close()


def test_apply_button_inside_open_shadow_root_is_observable():
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True);page=b.new_page()
        page.set_content('<div id="host"></div>')
        page.evaluate("document.querySelector('#host').attachShadow({mode:'open'}).innerHTML='<button>Apply now</button>'")
        c=next(c for c in page.evaluate(OBSERVE)['controls'] if c['label']=='Apply now')
        assert element_at(page,c['index']).inner_text()=='Apply now'
        b.close()


def test_ashby_yes_no_buttons_preserve_question_and_checked_answer():
    from career_agent.applying import read_field_values,verified_answer
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True);page=b.new_page()
        html='''<div class="ashby-application-form-field-entry" data-field-entry-id="travel"><label class="ashby-application-form-question-title _required_x">Can you travel?</label><button data-option="yes" aria-pressed="true">Yes</button><button data-option="no" aria-pressed="false">No</button></div>'''
        page.route('https://jobs.ashbyhq.com/**',lambda route:route.fulfill(body=html,content_type='text/html'))
        page.goto('https://jobs.ashbyhq.com/example/job')
        o=page.evaluate(OBSERVE);yes,no=o['controls']
        assert yes['label']==no['label']=='Can you travel?'
        assert yes['type']=='radio' and yes['checked'] and not no['checked']
        assert verified_answer(yes,{'answers':{'Can you travel?':'Yes'}})[1]=='Yes'
        assert read_field_values(page,o)[0]['checked']
        b.close()


def test_linkedin_yes_no_checkboxes_expose_their_fieldset_question():
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True);page=b.new_page()
        html='''<div componentkey="question1"><p>Are you authorized?*</p><fieldset><div><div><input type="checkbox" id="y"><label for="y"></label></div><p>Yes</p></div><div><div><input type="checkbox" id="n"><label for="n"></label></div><p>No</p></div></fieldset></div>'''
        page.route('https://www.linkedin.com/**',lambda route:route.fulfill(body=html,content_type='text/html'))
        page.goto('https://www.linkedin.com/jobs/view/123/')
        yes,no=page.evaluate(OBSERVE)['controls']
        assert yes['type']==no['type']=='radio'
        assert yes['label']=='Are you authorized?*' and yes['option_label']=='Yes'
        assert no['option_label']=='No' and yes['name']==no['name']
        b.close()


def test_native_radio_group_uses_question_and_exact_options():
    from career_agent.applying import screening_questions, screening_options
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True); page=b.new_page()
        page.set_content('''<fieldset><legend>Authorized to work?*</legend><label><input name="auth" type="radio" required>Yes</label><label><input name="auth" type="radio" required>No</label></fieldset><fieldset><label class="ashby-application-form-question-title _required_x">Experience? Select all that apply.</label><label for="epic">Epic</label><input id="epic" name="experience" type="radio"><label for="other">Other</label><input id="other" name="experience" type="radio"></fieldset>''')
        observed=page.evaluate(OBSERVE)
        questions=screening_questions(observed['controls'])
        assert questions==['Authorized to work?*','Experience? Select all that apply.']
        assert screening_options(page,observed,questions)=={questions[0]:['Yes','No'],questions[1]:['Epic','Other']}
        assert all(c['selection_mode']=='single' for c in observed['controls'])
        b.close()


def test_visible_filename_with_upload_failure_is_not_success():
    import pytest
    from career_agent.applying import assert_no_upload_error
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True); page=b.new_page()
        page.set_content("<p>resume.pdf</p><p>The upload didn't finish. Check your connection and try again.</p>")
        with pytest.raises(ValueError,match='upload failure'): assert_no_upload_error(page)
        page.set_content('<p>resume.pdf attached</p>')
        assert_no_upload_error(page)
        b.close()


def test_accessible_names_and_file_field_headings_are_preserved():
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True);page=b.new_page()
        page.set_content('''<span id="city-label">Location</span><input aria-labelledby="city-label" aria-label="textbox"><div data-testid="field"><span id="resume-label">Résumé</span><label>Drop or select<input type="file"></label></div>''')
        controls=page.evaluate(OBSERVE)['controls']
        assert controls[0]['label']=='Location'
        assert controls[1]['label']=='Resume'
        b.close()


def test_autocomplete_popup_does_not_hide_application_fields():
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True);page=b.new_page()
        page.set_content('<input aria-label="Location" aria-haspopup="listbox"><div role="dialog"><ul role="listbox"><li role="option">Chicago</li></ul></div><input aria-label="Email">')
        o=page.evaluate(OBSERVE)
        assert not o['dialog_active']
        assert [c['label'] for c in o['controls']]==['Location','Email']
        assert o['controls'][0]['role']=='combobox'
        b.close()


def test_submit_button_is_not_relabelled_as_nearby_file_upload():
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True);page=b.new_page()
        page.set_content('<form><input id="cover_letter" type="file"><button type="submit">Submit Application</button></form>')
        controls=page.evaluate(OBSERVE)['controls']
        assert controls[-1]['label']=='Submit Application'
        b.close()

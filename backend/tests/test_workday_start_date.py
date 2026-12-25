import pytest
from playwright.sync_api import sync_playwright

from career_agent.ats_schema import ApplicationForm
from career_agent.deck_answers import ApplyProfile
from career_agent.store import Store
from career_agent.workday_fields import fill_step
from career_agent.workday_offline import URL


def date_widget(key, question):
    inputs = ''.join(f'<input required role="spinbutton" aria-label="{part}" '
                     f'data-automation-id="dateSection{part}-input">' for part in ('Month', 'Day', 'Year'))
    return f'<div data-automation-id="formField-{key}"><label>{question}*</label>{inputs}</div>'


@pytest.mark.parametrize('question', ['When are you available to start work?', 'What is your desired start date?'])
def test_workday_profile_start_date_stays_with_its_question(tmp_path, question):
    form = ApplicationForm(ats='workday', board='Careers', job_id='Example', title='Engineer',
                           apply_url=URL, source_url=URL, fields=[])
    card = {'job': {'company': 'Example', 'title': 'Engineer', 'url': URL}}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content(date_widget('prior', 'When did you start your previous job?') +
                         date_widget('start', question))
        rows, gaps, _, _ = fill_step(page, form, 'Application Questions', Store(tmp_path), 'test', card,
                                    {'start_date': '2096-02-29'}, ApplyProfile(), [], tmp_path, False,
                                    originals=True, written={})
        assert [r['value'] for r in rows] == [None, None, None, '2', '29', '2096']
        assert all(r['source'] == 'profile.start_date' and r['status'] == 'filled' for r in rows[3:])
        assert len(gaps) == 3
        browser.close()


@pytest.mark.parametrize('profile', [{}, {'start_date': 'unconfirmed'}])
def test_no_start_date_is_inferred(profile):
    from career_agent.ats_drafting import Answer
    from career_agent.ats_schema import FormField
    from career_agent.workday_fields import field_answer

    field = FormField(id='dateSectionYear-input', name='dateSectionYear-input', raw_type='spinbutton',
                      type='unsupported', required=True, label='What is your desired start date? · Year')
    answer = field_answer(field, Answer(), 'Application Questions', profile, ApplyProfile(), [])
    assert answer.value is None

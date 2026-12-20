from career_agent.ats_drafting import Answer
from career_agent.ats_schema import ApplicationForm, FormField
from career_agent.deck_answers import ApplyProfile, refresh_profile_answers, resolve_selected_sponsorship


def test_eligibility_follows_one_selected_work_country_across_refreshes():
    def control(key, label, options, kind='single_select'):
        return FormField(id=key, name=key, label=label, raw_type=kind, type=kind, required=True,
                         options=[dict(label=option, value=str(i)) for i, option in enumerate(options)])

    countries = control('where', 'Please select the country or countries you anticipate working in for the role '
                        'in which you are applying.', ['United States', 'Canada'], 'multi_select')
    auth = control('auth', 'Are you authorized to work in the location(s) you selected in your previous response?',
                   ['Yes', 'No'])
    visa = control('visa', 'Will you require Northwind to sponsor you for a work permit now or in the future '
                   'for the location(s) you selected in in your previous response?', ['Yes', 'No'])
    form = ApplicationForm(ats='greenhouse', board='northwind', job_id='demo', title='Analyst',
                           locations=['United States', 'Canada'], apply_url='https://example.test/apply', source_url='',
                           fields=[countries, auth, visa])
    job = dict(company='Northwind', location='United States')
    profile = dict(work_countries=['United States'], work_authorization={'United States': True, 'Canada': False},
                   visa_sponsorship={'United States': False, 'Canada': True})
    answers = {f.id: Answer().model_dump() for f in form.fields}

    def refresh():
        refresh_profile_answers(form, job, answers, lambda: (profile, ApplyProfile(), {}))
        return [answers[key]['value'] for key in ('auth', 'visa')]

    assert refresh() == ['0', '1']
    assert refresh() == ['0', '1']
    answers['where'] = Answer(value=['1'], source='job_answer', needs_review=False).model_dump()
    resolve_selected_sponsorship(form, job, answers, profile, {}, edits={'where'})
    assert all(not answers[key]['value'] for key in ('auth', 'visa'))
    assert refresh() == ['1', '0']
    for chosen in (['0', '1'], ['unknown'], []):
        answers['where']['value'] = chosen
        assert refresh() == [None, None]

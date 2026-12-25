from types import SimpleNamespace

from career_agent.ats_schema import FormField
from career_agent.deck_written import written_drafts, writing_sample


def field(name, label, kind='textarea', **kwargs):
    return FormField(id=name, name=name, label=label, type=kind, raw_type=kind, required=True, **kwargs)


def profile(bullet, title):
    row = dict(id='b', key='experience.a.bullet.1', status='active', confidence=1, value=bullet, quote=bullet)
    return {'current_title': title}, None, {'experience': [row], 'rule_rows': [row]}


def test_written_answers_change_with_profile_and_job():
    job = dict(company='Example', title='Cloud Engineer')
    form = SimpleNamespace(fields=[
        field('aws', 'Do you have experience using AWS? If so please explain.'),
        field('level', 'What is your seniority level?', 'text'),
        field('years', 'Years spent supporting satellite uplinks?', 'number'),
    ])
    answers = {f.id: {} for f in form.fields}
    designer = profile('Created a new typeface for an exhibition.', 'Junior Designer')
    engineer = profile('Built a data warehouse on AWS.', 'Senior Engineer')
    first = written_drafts(form, job, answers, designer)
    second = written_drafts(form, job, answers, engineer)
    assert 'aws' not in first
    assert second['aws']['value'] == 'I built a data warehouse on AWS.'
    assert second['aws']['evidence'][0]['id'] == 'b'
    assert (first['level']['value'], second['level']['value']) == ('Junior', 'Senior')
    assert 'years' not in first and 'years' not in second
    assert all(a['needs_review'] for a in [*first.values(), *second.values()])
    assert 'AWS' in writing_sample(job, engineer)
    assert 'AWS' not in writing_sample(job, designer)


def test_followups_use_selected_labels_and_preserve_edits_and_alternative_uploads():
    candidate = profile('Developed training materials for field researchers.', 'Analyst')
    form = SimpleNamespace(fields=[
        field('via', 'How did you hear about us?', 'multi_select', options=[dict(value='board', label='LinkedIn')]),
        field('where', 'Please give details about the option selected above.'),
        field('past', 'Are you a former employee?', 'boolean'),
        field('details', 'If yes, provide your title.'),
        field('resume', 'Resume', 'file', file_upload=True, alternative_group='cv'),
        field('alternative', 'Paste resume', alternative_group='cv'),
        field('notes', 'Describe your experience.'),
    ])
    answers = {f.id: {} for f in form.fields}
    answers.update(via={'value': ['board']}, past={'value': 'No'}, resume={'value': 'resume'},
                   notes={'source': 'job_answer'})
    result = written_drafts(form, {'company': 'Example'}, answers, candidate)
    assert {k: a['value'] for k, a in result.items()} == {'where': 'LinkedIn job posting', 'details': 'N/A'}


def test_record_controls_never_receive_numeric_or_text_placeholders():
    candidate = profile('Designed an inventory system for schools.', 'Engineer')
    form = SimpleNamespace(fields=[
        field('postal', 'ZIP code', 'text'),
        field('seniority', 'What is your seniority level?', 'text'),
        field('accommodation', 'Do you need any accommodations?', 'text'),
        field('aliases', 'List your previous names', 'text'),
        field('permissions', 'What licenses do you currently hold?', 'text').model_copy(update={'required': False}),
        field('number', 'What is your driving licence number?', 'number'),
        field('year', 'Education History — End year', 'number').model_copy(update={'raw_type': 'EducationHistory.endDate-year'}),
        field('month', 'Start date month', 'text'),
    ])
    answers = {f.id: {} for f in form.fields}
    assert written_drafts(form, {'company': 'Example'}, answers, candidate) == {}


def test_affirmative_followup_uses_the_skill_named_by_its_parent():
    candidate = profile('Built dashboards in Tableau for a retail team.', 'Engineer')
    form = SimpleNamespace(fields=[
        field('skill', 'Have you used Tableau?', 'boolean'),
        field('example', 'If yes, give an example.'),
    ])
    answers = {'skill': {'value': 'Yes'}, 'example': {}}
    result = written_drafts(form, {'company': 'Example'}, answers, candidate)
    assert result['example']['value'] == 'I built dashboards in Tableau for a retail team.'
    assert result['example']['needs_review']


def test_work_sample_uses_only_documented_projects():
    from career_agent.deck_written import work_sample

    job = dict(company='Example', title='Designer')
    assert work_sample(job, ({}, None, {})) is None
    candidate = profile('Designed a wayfinding system for the transit authority.', 'Designer')
    assert work_sample(job, candidate) == 'Selected projects\n\nI designed a wayfinding system for the transit authority.'


def test_unconfirmed_eligibility_text_never_asserts_a_credential():
    candidate = profile('Led a team of project managers.', 'Engineer')
    form = SimpleNamespace(fields=[field('cert', 'Do you have PMP certification?')])
    answers = {'cert': {}}
    response = written_drafts(form, {'company': 'Example'}, answers, candidate)['cert']
    assert response['value'] == 'Could we discuss the certification requirements for this role?'
    assert response['needs_review'] and not response['evidence']
    answers['cert'] = {'source': 'job_answer', 'value': 'No'}
    assert not written_drafts(form, {'company': 'Example'}, answers, candidate)


def test_short_answers_keep_the_relevant_sentence_and_source():
    from career_agent.review_examples import example_answer

    task = 'I assigned tickets to the service team and checked in with users after resolution.'
    intro = 'I coordinated the installation of new equipment at several regional offices during a busy season for the operations team.'
    form = SimpleNamespace(ats='greenhouse', fields=[
        field('tools', 'Do you have experience using Atlassian tools in project management?', 'text')])
    answer = written_drafts(form, dict(company='Example'), {'tools': {}}, profile(f'{intro} {task}', 'Manager'))['tools']
    assert len(answer['value']) <= 255 and answer['value'].endswith(task)
    assert answer['needs_review'] and answer['evidence'][0]['id'] == 'b'
    fact = 'I trained an AI model to group batches of handwritten delivery notes by the depot responsible for each one.'
    interest = example_answer('Describe your interest in AI and the law.', '', fact)
    assert len(interest) <= 255 and interest.startswith(fact) and 'lawyers' in interest

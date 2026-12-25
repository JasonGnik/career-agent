import pytest

from career_agent.apply_deck import complete_review, missing
from career_agent.ats_drafting import Answer
from career_agent.ats_schema import ApplicationForm, FormField
from career_agent.deck_answers import ApplyProfile


def question(key, label, *labels, kind='single_select', section='Application', required=True):
    options = [dict(label=text, value=f'{key}-{n}') for n, text in enumerate(labels)]
    return FormField(id=key, name=key, type=kind, raw_type=kind, label=label, section=section,
                     options=options, required=required)


def review(profile, fields, *, born=None, rows=(), expected_missing=()):
    form = ApplicationForm(ats='lever', board='sample', job_id='1', title='Designer',
                           apply_url='', source_url='', fields=fields)
    job = dict(company='Example', location='Seattle, WA', title='Designer')
    answers = {f.id: Answer().model_dump() for f in fields}
    evidence = dict(disclosures=profile.pop('eeo', {}), rule_rows=rows)
    candidate = (profile, ApplyProfile(date_of_birth=born), evidence)
    complete_review(form, dict(answers=answers), job, candidate, applied=True)
    assert missing(form, answers) == [[key] for key in expected_missing]
    return answers


@pytest.mark.parametrize(('state', 'born', 'sponsorship', 'languages', 'disability', 'gpa', 'expected'), [
    ('CA', '2000-01-01', False, '', 'No', '3.6', ('Yes', 'Yes', 'No', None, None, 'ada-1')),
    ('OR', '2012-01-01', True, 'French (native), English', 'Yes', '2.8',
     ('No', 'No', 'Yes', 'Yes', ['languages-0', 'languages-1'], 'ada-0')),
])
def test_review_uses_each_applicants_interview(state, born, sponsorship, languages, disability, gpa, expected):
    profile = dict(state=state, country='United States', visa_sponsorship={'United States': sponsorship},
                   answer_preferences=dict(languages=languages, gpa=gpa), eeo={'disability': disability})
    section = 'External Partner Acknowledgement'
    fields = [
        question('local', 'Are you a resident of California?', kind='boolean', section=section),
        question('age', 'Are you over the age of 18?', kind='boolean'),
        question('visa', 'Will you now or in the future require visa sponsorship?', kind='boolean'),
        question('french', 'Can you speak French fluently?', kind='boolean'),
        question('languages', 'Language skills', 'French (FRA)', 'English (ENG)', kind='multi_select'),
        question('ada', 'DisabilityStatus', 'Yes, I have a disability', 'No, I do not have a disability'),
        question('gpa', 'GPA', kind='number', required=False),
        question('share', 'Please share my resume with your partners.', kind='boolean', section=section),
        question('history', 'Have you applied here before?', kind='boolean'),
    ]
    answers = review(profile, fields, born=born, expected_missing=() if languages else ('french', 'languages'))
    assert tuple(a['value'] for a in answers.values()) == (*expected, gpa, 'Yes', 'No')
    for key in ('age', 'ada', 'gpa'):
        assert not answers[key]['needs_review']
    for key in ('share', 'history', 'french'):
        assert answers[key]['needs_review']
    assert answers['languages']['needs_review'] == (not languages)


def test_review_uses_employer_ids_for_proposals():
    fields = [
        question('commute', 'Which location can you commute to?', 'San Jose', 'Seattle', 'Neither'),
        question('privacy', 'GDPR', 'I disagree', 'Acknowledge / Confirm'),
        question('level', 'Rate your familiarity with sailing.', 'Basic familiarity', 'No experience', 'Advanced'),
        question('tools', 'Which tools have you used?', 'Figma', 'Sketch', 'None', kind='multi_select'),
        question('job', 'Have you ever been terminated from a role?', 'Yes', 'No'),
        question('ties', 'Are you affiliated with us?', 'Yes', 'No, I have no prior affiliation'),
        question('offers', 'Do you have any outstanding offers?', 'No', 'Yes'),
        question('shift', 'Are you able to commit to a part-time internship?', 'No', 'Yes'),
    ]
    answers = review(dict(answer_preferences={}), fields, rows=[dict(key='skills.design', value='Sketch')],
                     expected_missing=('level', 'job'))
    assert [a['value'] for a in answers.values()] == [
        'commute-1', 'privacy-1', None, ['tools-1'], None, 'ties-1', 'offers-0', 'shift-1']
    assert all(a['needs_review'] for a in answers.values())

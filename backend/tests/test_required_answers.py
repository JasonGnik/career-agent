from datetime import date

from career_agent.ats_schema import FormField
from career_agent.required_answers import draft_required


def field(label, kind='text', **kwargs):
    return FormField(id=label, name=label, label=label, type=kind, raw_type=kind, required=True, **kwargs)


def test_location_picker_uses_full_residence_only_for_applicant_location():
    from career_agent.review_drafts import required_draft

    profile = {'location': 'Boston, MA, United States'}
    evidence = {'interview': {'degree.held': 'bachelor'}}
    home = field('Location', 'location', description='Provide your country/state of tax residency.')
    answer = required_draft(home, profile, evidence)
    assert answer.value == profile['location'] and answer.needs_review
    assert required_draft(field('Preferred work location', 'location'), profile, evidence) is None


def test_drafts_one_form_for_review_with_resume_and_posting_context():
    fields = [field('School'), field('Tools', 'multi_select', options=[
        dict(value='1', label='SQL'), dict(value='2', label='Python')]),
        field('Relocate?', 'single_select', options=[dict(value='0', label='Yes')]),
        field('Why?', 'textarea'), field('GPA', 'number')]
    calls = []

    def propose(step, context):
        calls.append(context)
        return dict(answers=[dict(field_id=f['id'], answer=text, ask='') for f, text in zip(context['questions'], [
            context['resume']['education.school'], 'Python\nSQL', 'Yes', 'I like building tools.', '3.5'])][::-1])

    answers = draft_required(propose, fields, {'company': 'Example'}, {'location': 'Boston', 'answers': {'private': 'secret'}},
                             {'rule_rows': [dict(key='education.school', value='Sample University')]}, date.today())
    assert len(calls) == 1
    assert calls[0]['job']['company'] == 'Example'
    assert calls[0]['profile'] == {'location': 'Boston'}
    assert [a.value for a in answers.values()] == ['Sample University', ['2', '1'], '0', 'I like building tools.', '3.5']
    assert all(a.needs_review and a.source == 'required draft' for a in answers.values())


def test_unsafe_invalid_and_missing_answers_prompt_the_applicant_individually():
    fields = [field('Consent?', 'boolean', description='Biometric identity verification'),
              field('Have clearance?', 'boolean'), field('Level', 'single_select', options=[dict(value='a', label='Basic')]),
              field('GPA', 'number'), field('Recording'), field('Omitted'), field('Available?', 'boolean')]

    def propose(step, context):
        return dict(answers=[dict(field_id=f['id'], answer=text, ask='' if text else 'Provide your recording.')
                             for f in context['questions']
                             if (text := ['Yes', 'Yes', 'Advanced', 'abc', '', None, 'No'][int(f['id']) - 1]) is not None])

    answers = draft_required(propose, fields, {}, {}, {}, date.today())
    assert answers.pop('Available?').value == 'No'
    assert all(not a.value and a.needs_review and a.reason for a in answers.values())
    assert 'biometric' in answers['Consent?'].reason
    assert answers['Recording'].reason == 'Provide your recording.'


def test_clearance_requires_support_from_the_interview():
    def propose(step, context):
        return dict(answers=[dict(field_id='1', answer='No', ask='')])

    fields = [field('Current clearance?', 'boolean')]
    for interview, expected in [({}, None), ({'clearance.held': 'none'}, 'No'), ({'clearance.held': 'secret'}, None)]:
        answers = draft_required(propose, fields, {}, {}, dict(interview=interview), date.today())
        assert answers['Current clearance?'].value == expected


def test_greenhouse_text_fits_without_cutting_off_a_sentence():
    first = 'I built SQL checks to catch missing package scans.'
    long = first + ' I also worked on' + ' tracking' * 30 + '.'

    def propose(step, context):
        return dict(answers=[dict(field_id=q['id'], answer=long, ask='') for q in context['questions']])

    short = field('Briefly describe your work.').model_copy(update={'raw_type': 'input_text'})
    essay = field('Tell us about your work.', 'textarea')
    answers = draft_required(propose, [short, essay], {}, {}, {}, date.today())
    assert answers[short.id].value == first
    assert answers[essay.id].value == long


def test_profile_presence_questions_use_saved_links_without_exposing_urls():
    question = field('Do you have a LinkedIn profile?', 'boolean')

    def propose(step, context):
        assert context['saved_links'] == ['linkedin_url']
        assert 'example.invalid' not in str(context)
        return dict(answers=[dict(field_id='1', answer='Yes', ask='')])

    profile = dict(linkedin_url='https://example.invalid/profile', github_url='')
    answer = draft_required(propose, [question], {}, profile, {}, date.today())[question.id]
    assert answer.value == 'Yes' and answer.needs_review


def test_positive_experience_requires_a_relevant_resume_fact_not_the_posting():
    fields = [field('Have you integrated AI tools into your daily workflows?'),
              field('Have you used SQL?', 'boolean'),
              field('Are you proficient in Git?', 'single_select', options=[
                  dict(value='1', label='Yes'), dict(value='0', label='No')]),
              field('Have you used Kubernetes?', 'boolean'),
              field('Are you willing to learn AI tools?', 'boolean'),
              field('Have you never used these tools?', 'boolean')]

    def propose(step, context):
        return dict(answers=[dict(field_id=f['id'], answer='Yes', ask='', resume_key=k) for f, k in zip(
            context['questions'], ['skills.sql', 'skills.sql', 'skills.git', 'invented', '', ''], strict=True)])

    evidence = dict(rule_rows=[dict(key='skills.sql', value='SQL'), dict(key='skills.git', value='Git')])
    job = dict(description='We use AI tools, SQL, Git and Kubernetes.')
    answers = draft_required(propose, fields, job, {}, evidence, date.today())
    assert [a.value for a in answers.values()] == ['No', 'Yes', '1', 'No', 'Yes', 'Yes']
    assert all(a.needs_review for a in answers.values())


def test_review_note_does_not_discard_a_valid_essay_or_replace_a_personal_task():
    story = field('What made you apply to this role?', 'textarea')
    recording = field('Provide a link to your voice recording.')

    def propose(step, context):
        return dict(answers=[dict(field_id='1', answer='I want to improve delivery tracking.', ask='Add details?'),
                             dict(field_id='2', answer='N/A', ask='Please record your response.')])

    answers = draft_required(propose, [story, recording], {}, {}, {}, date.today())
    assert answers[story.id].value == 'I want to improve delivery tracking.'
    assert answers[story.id].needs_review and answers[story.id].reason == 'Add details?'
    assert not answers[recording.id].value and 'record' in answers[recording.id].reason


def test_incomplete_batch_recovers_only_unanswered_fields():
    fields = [field('Give an example of exceptional performance.', 'textarea'), field('Years of relevant work?'),
              field('Available to relocate?', 'boolean'), field('Provide a link to your voice recording.')]
    calls = []

    def propose(step, context):
        calls.append([q['label'] for q in context['questions']])
        values = [('', 'Give an example.'), ('', ''), ('Yes', ''), ('', 'Attach your recording.')] if len(calls) == 1 else [
            ('I reduced query latency.', ''), ('0', '')]
        return dict(answers=[dict(field_id=q['id'], answer=value, ask=ask)
                             for q, (value, ask) in zip(context['questions'], values, strict=True)])

    answers = draft_required(propose, fields, {}, {}, {}, date.today())
    assert [a.value for a in answers.values()] == ['I reduced query latency.', '0', 'Yes', None]
    assert calls == [[f.label for f in group] for group in (fields, fields[:2])]
    assert all(a.needs_review for a in answers.values())


def test_unfinished_text_is_retried_and_never_placed_in_review():
    story = field('Describe your last role.', 'textarea')
    choice = field('Team', 'single_select', options=[dict(value='a', label='Engineering [remote]')])
    unfinished = 'I built a reporting tool. I disliked [please add a detail].'
    complete = 'I built a reporting tool.'
    for replacement in (complete, unfinished):
        calls = []

        def propose(step, context):
            calls.append([q['id'] for q in context['questions']])
            texts = [unfinished, 'Engineering [remote]'] if len(calls) == 1 else [replacement]
            return dict(answers=[dict(field_id=k, answer=v, ask='') for k, v in zip(calls[-1], texts, strict=True)])

        answers = draft_required(propose, [story, choice], {}, {}, {}, date.today())
        assert calls == [['1', '2'], ['1']]
        assert answers[choice.id].value == 'a'
        assert answers[story.id].value == (complete if replacement == complete else None)
        assert answers[story.id].needs_review and answers[story.id].reason


def test_interrupted_answer_can_recover_once_without_retrying_provider_limits():
    import pytest
    from career_agent.providers import ProviderLimit, ProviderTimeout

    question = field('What would your biggest challenge be?', 'textarea')
    calls = []

    def propose(step, context):
        calls.append(context)
        if len(calls) == 1:
            raise ProviderTimeout()
        return dict(answers=[dict(field_id='1', answer='I would start with delayed feeds.', ask='')])

    answer = draft_required(propose, [question], {}, {}, {}, date.today())[question.id]
    assert answer.value == 'I would start with delayed feeds.' and answer.needs_review
    assert len(calls) == 2
    for exception, expected in [(ProviderTimeout, 2), (ProviderLimit, 1)]:
        calls.clear()

        def fail(step, context):
            calls.append(context)
            raise exception()

        with pytest.raises(exception):
            draft_required(fail, [question], {}, {}, {}, date.today())
        assert len(calls) == expected


def test_word_range_retries_only_the_short_answer_and_keeps_a_usable_first_draft():
    story = field('Why this work?', 'textarea', description='<p>Great answers are often 8–15 words.</p>')
    detail = field('Can you travel?', 'boolean')
    first = 'I like transit work.'
    complete = 'I want to keep bus riders informed when arrivals change.'
    for revision in (complete, '', 'I do.'):
        calls = []

        def propose(step, context):
            questions = context['questions']
            assert questions[0]['target_words'] == 11
            calls.append([q['id'] for q in questions])
            text = first if len(calls) == 1 else revision
            return dict(answers=[dict(field_id=q['id'], answer=text if q['id'] == '1' else 'Yes', ask='')
                                 for q in questions])

        answers = draft_required(propose, [story, detail], {}, {}, {}, date.today())
        assert calls == [['1', '2'], ['1']]
        assert answers[detail.id].value == 'Yes'
        assert answers[story.id].value == (complete if revision == complete else first)
        if revision != complete:
            assert '8' in answers[story.id].reason and '15' in answers[story.id].reason



def test_writing_rates_differ_from_word_limits():
    from career_agent.deck_writing import length_issue

    assert not length_issue('Can you type 50-70 words per minute?', 'Yes.')
    assert length_issue('Use at most 5 words per answer.', 'I built a tool for shift leads.')

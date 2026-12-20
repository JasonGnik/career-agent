from career_agent.ats_schema import FormField
from career_agent.deck_writing import write_materials


def question(label, description=''):
    return FormField(id='q', name='q', type='textarea', raw_type='textarea',
                     required=True, label=label, description=description)


def test_stable_resume_and_profile_prefix_for_different_postings():
    facts = [dict(id=str(i), key=f'experience.role{i}.bullet', quote=f'I migrated database number {i}.')
             for i in range(20)]
    facts.extend([dict(id='study', key='education.0.degree', quote='Bachelor of Arts in Design'),
                  dict(id='vignette', key='stories.work', quote='I interviewed the operators before building filters.')])
    contexts = []

    def call(step, context):
        if step.name == 'draft_apply_answers':
            contexts.append(context)
            return {'responses': []}
        return {'supported_indices': []}

    for company, work in [('Pine', 'Interviewed operators'), ('Ash', 'Database design')]:
        job = dict(company=company, title='Designer', description=f'{work} for schools.')
        field = question(f'Why {company}?', '<p>We like answers of 200–400 words.</p>')
        write_materials(call, job, facts, [field], include_letter=False, motivation_ids=['q'])
    assert contexts[0]['facts'] == contexts[1]['facts']
    assert {row['id'] for row in contexts[0]['facts']} == {row['id'] for row in facts}
    for context, company in zip(contexts, ['Pine', 'Ash'], strict=True):
        assert context['posting']['company'] == company and context['posting']['title'] == 'Designer'
        assert 'for schools.' in context['posting']['description']
        assert '200–400 words' in context['questions']['q']


def test_motivation_preserves_audited_prose_without_pasting_resume_text():
    fact = dict(id='f', key='experience.qa.bullet', quote='I found duplicate orders while testing exports.')
    job = dict(company='Pine', title='Engineer', description='Help merchants avoid double charges.')
    text = 'I want to help merchants avoid charging customers twice. I caught duplicate orders in export tests.'
    checked = []

    def call(step, context):
        if step.name == 'draft_apply_answers':
            return dict(responses=[dict(field_id='q', answer=dict(text=text, fact_ids=['f']))])
        if step.name == 'check_atomic_claims':
            checked.append(context['line'])
            return dict(claims=[dict(text=context['line'], types=['plain'], basis='candidate',
                                     fact_ids=['f'], reason='Supported paraphrase.', verdict='supported')])
        assert step.name == 'check_apply_card'
        assert context['units'][0]['text'] == text
        return dict(supported_indices=[0])

    _, answers, _, _ = write_materials(call, job, [fact], [question('Why this role?')], include_letter=False)
    assert checked == ['I caught duplicate orders in export tests.']
    assert answers['q'].value == text and answers['q'].needs_review


def test_auditor_cannot_release_a_draft_above_the_character_limit():
    fact = dict(id='a', quote='I managed equipment inventory.')
    job = dict(company='Pine', title='Associate', description='Supervise inventory.')
    field = question('Why Pine?', 'Maximum 40 characters.')

    def call(step, context):
        if step.name == 'draft_apply_answers':
            return dict(responses=[dict(field_id='q', answer=dict(
                text='I want to supervise inventory. I managed equipment inventory.', fact_ids=['a']))])
        assert step.name == 'check_apply_card'
        assert '40 characters' in context['units'][0]['local_issue']
        return dict(supported_indices=[0])

    assert not write_materials(call, job, [fact], [field], include_letter=False, motivation_ids=['q'])[1]


def test_short_citations_return_to_the_original_profile_id():
    fact = dict(id='a' * 32, key='experience.qa.bullet', quote='I tested imports.')
    job = dict(company='Pine', title='Engineer', description='Validate incoming data feeds.')
    text = 'I want to help prevent missing reports. I tested imports.'

    def call(step, context):
        if step.name == 'draft_apply_answers':
            ref = context['facts'][0]['id']
            assert len(ref) < 12
            return dict(responses=[dict(field_id='q', answer=dict(text=text, fact_ids=[ref]))])
        assert step.name == 'check_apply_card'
        return dict(supported_indices=[0])

    _, answers, refs, _ = write_materials(call, job, [fact], [question('Why Pine?')],
                                         include_letter=False, motivation_ids=['q'])
    assert answers['q'].evidence == [fact]
    assert refs[0]['fact_ids'] == [fact['id']]


def test_cannot_substitute_an_unrelated_customer_for_requested_sales_experience():
    fact = dict(id='f', key='experience.sales.bullet', quote='I sold radios to schools.')
    job = dict(company='Pine', title='Sales', description='Sell radios to airlines.')

    def call(step, context):
        if step.name == 'draft_apply_answers':
            return dict(responses=[dict(field_id='q', answer=dict(text=fact['quote'], fact_ids=['f']))])
        assert step.name == 'check_apply_card'
        assert 'customer market' in context['units'][0]['local_issue']
        return dict(supported_indices=[0])

    field = question('Describe your experience selling into airlines.')
    assert not write_materials(call, job, [fact], [field], include_letter=False)[1]


def test_one_incident_does_not_support_an_invented_pattern():
    fact = dict(id='a', quote='I fixed a duplicate import.')
    job = dict(company='Pine', title='Engineer', description='Validate incoming data feeds.')

    def call(step, context):
        if step.name == 'draft_apply_answers':
            return dict(responses=[dict(field_id='q', answer=dict(
                text='I keep seeing duplicates in client imports. I would like to fix that.', fact_ids=['a']))])
        assert step.name == 'check_apply_card'
        assert 'pattern' in context['units'][0]['local_issue']
        return dict(supported_indices=[0])

    assert not write_materials(call, job, [fact], [question('Why this role?')], include_letter=False)[1]


def test_failed_motivation_gets_one_audited_revision_without_repeating_passing_answers():
    fact = dict(id='f', key='experience.qa.bullet', quote='I tested incoming orders.')
    job = dict(company='Pine', title='Engineer', description='Catch duplicate orders.')
    fields = [question('Why Pine?'), question('Why this role?').model_copy(update={'id': 'other'})]
    seen = []

    def call(step, context):
        if step.name == 'draft_apply_answers':
            seen.append(list(context['questions']))
            assert 'revision' not in context['posting']
            return dict(responses=[dict(field_id=k, answer=dict(
                text='I keep seeing duplicates.' if k == 'q' and 'revision' not in context
                else 'I want to catch duplicates. I tested incoming orders.', fact_ids=['f']))
                for k in context['questions']])
        assert step.name == 'check_apply_card'
        return dict(supported_indices=[u['index'] for u in context['units'] if not u['local_issue']],
                    repairs=[dict(index=u['index'], text='I keep seeing new errors.', fact_ids=['f'],
                                  reason='Remove the generalization.') for u in context['units'] if u['local_issue']])

    _, answers, refs, _ = write_materials(call, job, [fact], fields, include_letter=False, motivation_ids=['q', 'other'])
    assert seen == [['q', 'other'], ['q']]
    assert set(answers) == {'q', 'other'}
    assert len(refs) == 2 and all(not r['review_issue'] for r in refs)


def test_narrative_evidence_does_not_mix_projects_or_infer_opinions():
    from career_agent.deck_writing import narrative_issue

    facts = ['Led the 3-month North Harbour launch.', 'Joined a 7-month migration.']
    assert narrative_issue('Why us?', 'I led the 7-month North Harbour launch.', facts)
    assert not narrative_issue('Why us?', 'I led the 3-month North Harbour launch. I joined a 7-month migration.', facts)
    prompt = 'What did you like and dislike about your job?'
    assert narrative_issue(prompt, 'I managed a launch.', facts)
    assert not narrative_issue(prompt, 'I liked my team but disliked travel.', ['I liked my team but disliked travel.'])

from types import SimpleNamespace

from career_agent import claim_checker
from career_agent.ats_schema import FormField
from career_agent.deck_writing import write_materials
from career_agent.store import Store


def field(key, label):
    return FormField(id=key, name=key, label=label, type='textarea', raw_type='textarea', required=True)


def test_profile_examples_and_gaps_resolve_offline():
    fields = [field('why', 'Why this role?'), field('gap', 'Describe your experience as a carpenter.'),
              field('skill', 'Describe your experience with SQL.')]
    fact = dict(id='a', key='experience.work.bullet', quote='• I used SQL to review inventory discrepancies.')
    job = dict(description='You will analyze inventory discrepancies and prepare reports.')

    def unexpected(*args):
        raise AssertionError('Unexpected paid request')

    _, answers, citations, _ = write_materials(None, job, [fact], fields, include_letter=False)
    assert set(answers) == {'why', 'skill'}
    assert answers['skill'].value == fact['quote'][2:]
    assert answers['why'].value.endswith(fact['quote'][2:])
    assert all(a.needs_review and a.evidence == [fact] for a in answers.values())
    assert next(c for c in citations if c['target'] == 'gap')['review_issue']
    assert not write_materials(unexpected, dict(job, posting_flag=True), [fact], fields, include_letter=False)[1]

    def writer(step, context):
        if step.name == 'draft_apply_answers':
            assert set(context['questions']) == ({'why'} if 'revision' in context else {'why', 'skill', 'gap'})
            return {'responses': []}
        return {'supported_indices': []}

    assert not write_materials(writer, job, [fact], fields, include_letter=False)[1]


def test_checked_answer_reused_across_employers_with_new_field_ids(tmp_path):
    store = Store(tmp_path)
    text = 'I compared records. I documented discrepancies.'
    facts = [dict(id='f', quote=text, key='experience.work.bullet')]
    calls = []

    def call(step, context):
        calls.append(step.name)
        assert 'Acme' not in str(context)
        if step.name == 'draft_apply_answers':
            assert len(context['questions']) == 2
            return dict(responses=[dict(field_id=k, answer=dict(text=text, fact_ids=['f']))
                                   for k in context['questions']])
        if step.name == 'check_atomic_claims_batch':
            return dict(units=[dict(unit=u['unit'], claims=[
                dict(text=u['line'], basis='candidate', types=['plain'], fact_ids=['f'],
                     reason='Direct quotation.', verdict='supported')]) for u in context['units']])
        assert step.name == 'check_apply_card'
        return dict(supported_indices=[0, 1])

    def draft(call, company, fields, scope='one', voice='plain', description='Check records.'):
        return write_materials(call, dict(company=company, description=description), facts, fields,
                               include_letter=False, voice_sample=voice, cache=(store, scope))

    first = field('a', 'Describe your experience with accounting.')
    second = field('b', 'Tell us about your background in auditing.')
    duplicate = field('c', 'Describe your experience with accounting?')
    _, answers, refs, _ = draft(call, 'Acme', [first, second, duplicate])
    assert calls == ['draft_apply_answers', 'check_atomic_claims_batch', 'check_apply_card']
    assert set(answers) == {r['target'] for r in refs} == {'a', 'b', 'c'}
    calls.clear()
    _, warm, refs, _ = draft(call, 'Other', [duplicate])
    assert not calls and warm['c'] == answers['a'] and warm['c'].needs_review
    assert refs == [dict(target='c', text=text, fact_ids=['f'], review_issue='')]
    assert not draft(call, 'Other', [duplicate], description='Do not use AI for application answers.')[1]
    for change in [dict(scope='two'), dict(voice='new')]:
        draft(call, 'Other', [first, second], **change)
    facts[0]['quote'] += ' I reviewed the reports.'
    draft(call, 'Other', [first, second])
    assert calls.count('draft_apply_answers') == 3


def test_review_cache_is_bound_to_evidence_model_and_scope(tmp_path, monkeypatch):
    store = Store(tmp_path)
    provider = SimpleNamespace(name='anthropic', model='version-one')
    monkeypatch.setattr(claim_checker, 'create_provider', lambda *a, **kw: provider)
    calls = []

    def respond(*args):
        calls.append(1)
        return dict(claims=[dict(text='I tested it.', types=['plain'], fact_ids=['f'],
                                 reason='Recorded.', verdict='supported')])

    monkeypatch.setattr(claim_checker, 'structured_result', respond)
    for scope, quote, model in [('a', 'tested', 'one'), ('a', 'tested', 'one'), ('b', 'tested', 'one'),
                                ('b', 'tested', 'two'), ('b', 'designed', 'two')]:
        provider.model = model
        call = claim_checker.metered_calls(store, scope, 'test', replies={})
        call(claim_checker.ANALYZE, dict(line='I tested it.', cited_facts=[dict(id='f', quote=quote)]))
    assert len(calls) == 4


def test_ambiguous_questions_stay_available_for_review():
    job = dict(description='You will manage payroll.')
    facts = [dict(id='f', key='experience.work.bullet', quote='I managed software releases.')]
    fields = [field('why', 'Why this role?'), field('how', 'What did you do to improve efficiency?')]
    assert write_materials(None, job, facts, fields, include_letter=False) == ('', {}, [], [])


def test_only_checked_essays_replay_for_identical_application_inputs(tmp_path, monkeypatch):
    store = Store(tmp_path)
    question = field('why', 'Why Pine?')
    facts = [dict(id='f', quote='I mapped the routes.')]
    job = dict(company='Pine', title='Guide', description='Lead school tours.')
    calls = []

    def call(step, context):
        if step.name == 'draft_apply_answers':
            calls.append(step.name)
            return dict(responses=[dict(field_id='why', answer=dict(
                text='I would like to guide school groups. I mapped the routes.', fact_ids=['f']))])
        if step.name == 'check_atomic_claims':
            return dict(claims=[dict(text=context['line'], types=['plain'], basis='candidate', fact_ids=['f'],
                                     reason='Exact quote.', verdict='supported')])
        assert step.name == 'check_apply_card'
        return dict(supported_indices=[] if len(calls) == 1 else [0])

    def draft(scope='a', voice='plain'):
        return write_materials(call, job, facts, [question], include_letter=False,
                               motivation_ids=['why'], cache=(store, scope), voice_sample=voice)

    assert not draft()[1]
    original = draft()
    assert original[1]['why'].needs_review and original[1]['why'].source == 'model draft'
    assert draft() == original and len(calls) == 2
    draft(scope='b')
    draft(voice='different')
    job['title'] = 'Senior Guide'
    draft()
    question.description = 'Answer briefly.'
    draft()
    facts[0]['quote'] += ' I taught workshops.'
    draft()
    monkeypatch.setenv('CAREER_COVER_MODEL', 'new-model')
    draft()
    assert len(calls) == 8

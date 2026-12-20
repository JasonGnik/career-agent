from career_agent.apply_deck import answer_fact_inputs, review_profile
from career_agent.ats_drafting import Answer
from career_agent.ats_schema import ApplicationForm, FormField
from career_agent.finder.backlog import Backlog
from career_agent.form_questions import field_key, open_questions
from career_agent.store import Store


def field(label, kind='boolean'):
    return FormField(id=label, name=label, label=label, type=kind, raw_type=kind, required=True)


def test_prompt_only_for_unresolved_facts(tmp_path):
    store = Store(tmp_path)
    scope = 'local-candidate'
    (tmp_path / 'apply-profile.json').write_text('{"answer_preferences":{"willing_any_location":true}}')
    office = field('Are you willing to work in the office?')
    essay = field('Why Example?', 'textarea')
    unknown = field('Do you hold a driving license?')
    form = ApplicationForm(ats='ashby', board='example', job_id='abc', title='Engineer',
                           apply_url='', source_url='', fields=[essay, office, unknown])
    card = dict(finder_id=1, job=dict(company='Example', description='Build engines.'),
                form=form.model_dump(), status='needs_you',
                answers={f.id: Answer().model_dump() for f in form.fields})
    store.put(scope, 'apply_card', 'finder-1', card)
    assert [q['label'] for q in open_questions(store, scope, {}).values()] == [unknown.label]
    Backlog(store, scope)
    store.put(scope, 'settings', 'finder_pool', dict(ids=[]))
    assert not open_questions(store, scope, {})
    saved = field_key(form, unknown)
    assert list(open_questions(store, scope, {saved: 'Yes'})) == [saved]
    candidate = review_profile(store, scope)
    candidate[2].update(provider='test', sheet=[dict(id='s', key='skills.test', value='Hardware')])
    questions, fingerprint, targets = answer_fact_inputs(form, card, candidate)
    assert list(targets) == [unknown.id]
    assert [q['id'] for q in questions] == [unknown.id]
    assert card['answers'][office.id]['value'] is None
    assert not answer_fact_inputs(form, dict(card, answer_fact_inputs=fingerprint), candidate)[2]
    unknown.label = 'If yes, do you hold a driving license?'
    questions, _, _ = answer_fact_inputs(form, card, candidate)
    assert questions[0]['previous_question']['label'] == office.label

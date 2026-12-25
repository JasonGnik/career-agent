import pytest

from career_agent.apply_deck import deck, decide
from career_agent.ats_drafting import Answer
from test_deck_sensitive_review import ASHBY, SCOPE, URL, field, prepare, review, store


LEVEL = field('Security clearance', 'multi_select', options=[
    dict(label='Top Secret SCI with Polygraph', value='ts'),
    dict(label='Never held a clearance', value='none'),
])


@pytest.mark.parametrize('source', [
    'review draft', 'choice proposal', 'model draft', 'standing rule', 'profile.ai', 'eligibility proposal',
])
def test_old_clearance_proposals_cannot_survive_review_save_or_approval(store, source):
    old = Answer(value=['ts'], source=source, needs_review=False)
    card = prepare(store, URL, LEVEL, answers={LEVEL.id: old})
    assert not card['answers'][LEVEL.id]['value']
    assert card['status'] == 'needs_you'
    with pytest.raises(ValueError, match='changed'):
        decide(store, SCOPE, 1, action='accept', version=1, reviewed_answers={LEVEL.id: ['ts']})
    with pytest.raises(ValueError, match='required fields'):
        decide(store, SCOPE, 1, action='accept', **review(card))
    assert not store.claim()
    saved = decide(store, SCOPE, 1, action='save', version=card['version'])
    assert not saved['answers'][LEVEL.id]['value']
    assert not store.get(SCOPE, 'apply_card', 'finder-1')['answers'][LEVEL.id]['value']


def test_history_correction_refreshes_old_draft_but_never_overwrites_an_explicit_edit(store):
    old = Answer(value=['ts'], source='review draft')
    card = prepare(store, URL, LEVEL, answers={LEVEL.id: old})
    path = store.app_path.parent / 'apply-profile.json'
    path.write_text('{"answer_preferences":{"ever_held_clearance":false}}')
    updated, = deck(store, SCOPE)['cards']
    assert updated['answers'][LEVEL.id]['value'] == ['none']
    with pytest.raises(ValueError, match='changed'):
        decide(store, SCOPE, 1, action='accept', **review(card))
    decide(store, SCOPE, 1, action='save', version=updated['version'], edits={LEVEL.id: ['ts']})
    saved, = deck(store, SCOPE)['cards']
    assert saved['answers'][LEVEL.id]['source'] == 'job_answer'
    assert saved['answers'][LEVEL.id]['value'] == ['ts']


def test_unrecognized_list_never_keeps_a_first_option_guess(store):
    menu = field('Select your category', 'single_select', options=[
        dict(label='A', value='a'), dict(label='B', value='b')])
    old = Answer(value='a', source='review draft')
    card = prepare(store, URL, menu, answers={menu.id: old})
    assert not card['answers'][menu.id]['value']
    assert menu.id in card['review_question_ids']


def test_refresh_keeps_checked_narrative_without_requesting_another_draft(store):
    story = field('Describe your experience working with customers.', 'textarea')
    draft = Answer(value='I helped new customers schedule their first call.', source='model draft',
                   evidence=[dict(id='one', quote='Helped new customers schedule their first call.')])
    card = prepare(store, URL, story, answers={story.id: draft})
    assert card['answers'][story.id]['value'] == draft.value
    assert not card.get('draft_pending')


def test_reprepare_keeps_current_cited_prose_only_while_its_inputs_match(store):
    from career_agent.apply_deck import ANSWER_DRAFT_VERSION, ApplicationForm, restore_preparation

    story = field('Describe your experience working with customers.', 'textarea')
    fact = dict(id='one', quote='Helped new customers schedule their first call.')
    draft = Answer(value='I helped new customers schedule their first call.', source='model draft',
                   evidence=[fact], needs_review=True)
    story.control_id = '00000000-0000-0000-0000-000000000001_question'
    prepare(store, ASHBY, story, answers={story.id: draft})
    card = store.get(SCOPE, 'apply_card', 'finder-1')
    card['answer_draft_version'] = ANSWER_DRAFT_VERSION
    card['job']['description'] = 'Help customers get started.'
    form = ApplicationForm.model_validate(card['form'])

    def refreshed(question=story, facts=(fact,), current=None):
        answers = {story.id: (current or Answer()).model_dump()}
        restore_preparation(card, form.model_copy(update={'fields': [question]}), answers, {}, {}, facts)
        return answers[story.id]['value']

    assert refreshed() == draft.value
    new_id = '00000000-0000-0000-0000-000000000002_question'
    assert refreshed(story.model_copy(update={'control_id': new_id})) == draft.value
    assert refreshed(story.model_copy(update={'control_id': 'different'})) is None
    assert refreshed(facts=[]) is None
    assert refreshed(facts=[dict(fact, quote='Changed')]) is None
    assert refreshed(story.model_copy(update={'description': 'Do not use AI.'})) is None
    assert refreshed(current=Answer(value='New answer')) == 'New answer'
    card['answer_draft_version'] -= 1
    assert refreshed() is None
    card['answers'][story.id]['source'] = 'job_answer'
    assert refreshed(facts=[]) == draft.value


def test_posting_only_motivation_needs_a_matching_issue_free_check():
    from career_agent.apply_deck import ANSWER_DRAFT_VERSION, reusable_narrative

    prompt = field('Why do you want to work at Example?', 'textarea')
    value = 'I’d like to help small stores track inventory.'
    saved = Answer(value=value, source='model draft', needs_review=True).model_dump()
    check = dict(target=prompt.id, text=value, fact_ids=[], review_issue='')
    card = dict(job=dict(company='Example', description='Help small stores track inventory.'),
                answer_draft_version=ANSWER_DRAFT_VERSION, citations=[check])
    assert reusable_narrative(card, prompt, saved, [])
    for invalid in (dict(review_issue='Unsupported'), dict(text='A different answer'), dict(fact_ids=['missing'])):
        card['citations'] = [dict(check, **invalid)]
        assert not reusable_narrative(card, prompt, saved, [])

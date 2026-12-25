import pytest

from career_agent.apply_deck import deck, decide
from career_agent.ats_drafting import Answer
from test_deck_sensitive_review import SCOPE, URL, field, prepare, review, store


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

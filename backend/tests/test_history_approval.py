import pytest

from career_agent.apply_deck import decide
from career_agent.ats_drafting import Answer
from test_deck_sensitive_review import SCOPE, URL, field, prepare, review, store


@pytest.mark.parametrize('label', [
    'Have you done remote work before?',
    'Did you mentor interns?',
    'Were you on call?',
    'Has your team shipped a mobile app?',
    'Was your schedule flexible?',
])
def test_history_requires_an_answer(store, label):
    card = prepare(store, URL, field(label, 'boolean'))
    payload = review(card)
    assert payload['reviewed_answers'] == {label: None}
    with pytest.raises(ValueError):
        decide(store, SCOPE, 1, action='accept', anyway=True, **payload)
    assert not store.claim()


SHIFTS = [dict(value='one', label='Days'), dict(value='two', label='Nights')]


@pytest.mark.parametrize('question,value', [
    (field('Have you done remote work before?', 'boolean'), 'No'),
    (field('Which shifts did you cover?', 'single_select', options=SHIFTS), 'two'),
    (field('Which shifts did you cover?', 'multi_select', options=SHIFTS), ['two']),
])
def test_existing_history_proposal_needs_confirmation(store, question, value):
    label = question.id
    proposal = Answer(source='choice proposal', value=value)
    card = prepare(store, URL, question, answers={label: proposal})
    assert card['confirmation_ids'] == [label]
    payload = review(card)
    with pytest.raises(ValueError):
        decide(store, SCOPE, 1, action='accept', edits={label: value}, **payload)
    assert not store.claim()
    accepted = decide(store, SCOPE, 1, action='accept', confirmed_fields=[label],
                      edits={label: value}, **payload)
    assert accepted['status'] == 'filling'


@pytest.mark.parametrize('label,text', [
    ('How did you mentor interns?', 'I paired with them weekly.'),
    ('How have you coached new hires?', 'My approach was weekly pairing.'),
    ('Tell us about a time you guided a teammate.', 'My teammate needed help debugging.'),
    ('Describe a project where you mentored someone.', 'My role was coaching interns.'),
    ('What was your approach to onboarding junior engineers?', 'Weekly pairing.'),
    ('Describe your mentoring style.', 'I paired with interns weekly.'),
])
def test_history_draft_requires_field_confirmation(store, label, text):
    prose = field(label, 'textarea')
    draft = Answer(source='model draft', value=text)
    card = prepare(store, URL, prose, answers={label: draft})
    payload = review(card)
    assert payload['reviewed_answers'] == {label: draft.value}
    with pytest.raises(ValueError):
        decide(store, SCOPE, 1, action='accept', anyway=True, **payload)
    assert card['confirmation_ids'] == [label]
    assert not store.claim()
    assert not store.all(SCOPE, 'apply_answer')
    accepted = decide(store, SCOPE, 1, action='accept', confirmed_fields=[label],
                      edits=payload['reviewed_answers'], **payload)
    assert accepted['answers'][label]['value'] == draft.value
    assert store.claim()


def test_preference_and_company_motivation_allow_card_review(store):
    preference = field('Would you prefer remote work?', 'boolean')
    prose = field('Why are you interested in our company?', 'textarea')
    draft = Answer(source='model draft', value='I have a passion for accessible public transit.')
    card = prepare(store, URL, preference, prose, answers={prose.id: draft})
    accepted = decide(store, SCOPE, 1, action='accept', edits={preference.id: 'No'}, **review(card))
    assert accepted['answers'][preference.id]['value'] == 'No'
    assert accepted['answers'][prose.id]['value'] == draft.value

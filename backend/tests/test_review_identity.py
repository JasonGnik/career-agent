from career_agent.apply_deck import decide
from test_deck_sensitive_review import SCOPE, URL, field, prepare, review, store


def test_clearance_history_from_card_reaches_other_menus_but_current_status_is_not_history(store):
    active = field('Do you hold an active security clearance?', 'boolean')
    card = prepare(store, URL, active)
    decide(store, SCOPE, 1, action='save', version=1, edits={active.id: 'No'})
    options = [dict(label='Secret', value='s'), dict(label='Never held a clearance', value='n')]
    menu = field('Active Security Clearance(s)', 'multi_select', options=options)
    card = prepare(store, URL, menu)
    assert not card['answers'][menu.id]['value']
    decide(store, SCOPE, 1, action='accept', edits={menu.id: ['n']}, **review(card))
    other = field('Security clearance', 'single_select', options=[
        dict(label='Never held a clearance', value='other'), dict(label='Confidential', value='s')])
    assert prepare(store, URL, other)['answers'][other.id]['value'] == 'other'


def test_over_18_does_not_imply_date_of_birth_or_an_older_threshold(store):
    age = field('Are you over the age of 18?', 'boolean')
    prepare(store, URL, age)
    decide(store, SCOPE, 1, action='save', version=1, edits={age.id: 'Yes'})
    adult = field('Are you at least 18 years old?', 'boolean')
    older = field('Are you at least 21 years old?', 'boolean')
    dob = field('Date of birth', 'date')
    answers = prepare(store, URL, adult, older, dob)['answers']
    assert answers[adult.id]['value'] == 'Yes'
    assert not answers[older.id]['value']
    assert not answers[dob.id]['value']

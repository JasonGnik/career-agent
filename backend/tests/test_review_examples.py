import json

from career_agent.apply_deck import deck, decide, enqueue_prep, execute_deck
from career_agent.ats_schema import FormField
from career_agent.deck_offline import fixture_schema, seed
from career_agent.finder.backlog import Backlog
from career_agent.store import Store


def test_prepared_card_uses_cited_review_examples_when_writer_is_off(tmp_path, monkeypatch):
    store = Store(tmp_path / 'deck-offline')
    scope = 'local-candidate'
    Backlog(store, scope)
    seed(store, scope)
    prompts = {'interest': 'Why do you want to join Example Studio?',
               'values': 'Pick a company value and provide an example of it at work.',
               'skills': 'Describe your experience with large datasets.',
               'tools': 'Which AI tools are you using? How are you using them?',
               'fit': 'What do you know about Example Studio and why are you a good fit?',
               'gap': 'Tell us about a time you taught someone a skill.',
               'blocked': 'Why do you want to join us? Do not use AI for application answers.'}
    quote = 'Led customer implementations with Codex to analyze 15,000 records. Brought three teams together to test releases.'
    description = 'Example Studio builds tools for insurance. Manage multiple implementations in parallel.'

    def schema(posting):
        form = fixture_schema(posting)
        form.fields = [FormField(id=key, name=key, label=label, type='textarea', raw_type='textarea',
                                 required=True, description='We collaborate' if key == 'values' else '')
                       for key, label in prompts.items()]
        return form

    monkeypatch.setattr('career_agent.apply_deck.can_draft', lambda: False)
    with store.db() as db:
        db.execute("UPDATE profile_facts SET value=?, quote=? WHERE id='sample-tool'", (json.dumps(quote), quote))
        db.execute("UPDATE finder_jobs SET posting=json_set(posting, '$.description', ?) WHERE id=1", (description,))
    enqueue_prep(store, scope, 1)
    execute_deck(store, store.claim(), reader=schema)
    card = deck(store, scope)['cards'][0]
    for key in prompts.keys() - {'gap', 'blocked'}:
        answer = card['answers'][key]
        assert answer['value'] and '15,000 records' in answer['value'], key
        assert answer['evidence'][0]['quote'] == quote and answer['needs_review']
        assert key in card['review_question_ids'] and [key] not in card['missing']
    assert card['answers']['gap']['needs_review'] and not card['answers']['blocked']['value']
    assert 'insurance' in card['answers']['fit']['value']
    assert 'implementations' in card['answers']['interest']['value']
    assert 'together' in card['answers']['values']['value']
    assert {key for group in card['missing'] for key in group} == {'blocked'}
    decide(store, scope, 1, action='save', version=card['version'], edits={'interest': 'My own wording.'},
           reviewed_snapshot=card['review_snapshot'])
    assert deck(store, scope)['cards'][0]['answers']['interest']['value'] == 'My own wording.'
    with store.db() as db:
        db.execute("UPDATE profile_facts SET status='superseded' WHERE id='sample-tool'")
    updated = deck(store, scope)['cards'][0]
    assert '15,000' not in (updated['answers']['tools']['value'] or '')
    assert updated['answers']['interest']['value'] == 'My own wording.'

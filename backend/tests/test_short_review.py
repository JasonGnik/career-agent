import json

from career_agent.apply_deck import deck
from career_agent.ats_drafting import Answer
from career_agent.ats_schema import FormField
from test_deck_sensitive_review import SCOPE, URL, prepare, store


def test_short_greenhouse_example_replaces_only_unconfirmed_overflow(store):
    quote = 'Managed incoming customer records for the support group.'
    with store.db() as db:
        db.execute("UPDATE profile_facts SET value=?, quote=? WHERE id='sample-tool'", (json.dumps(quote), quote))
    fields = [FormField(id=k, name=k, label='What is your CRM / Salesforce experience level?',
                        type='text', raw_type='input_text', required=True) for k in ['long', 'edit', 'short']]
    prepare(store, URL, *fields)
    card = store.get(SCOPE, 'apply_card', 'finder-1')
    card['job']['description'] = 'Support our clients.'
    for f in fields:
        card['answers'][f.id] = Answer(value='I managed customer records. ' * (1 if f.id == 'short' else 11),
                                       source='job_answer' if f.id == 'edit' else 'model draft').model_dump()
    store.put(SCOPE, 'apply_card', 'finder-1', card)
    answers = deck(store, SCOPE)['cards'][0]['answers']
    assert answers['long']['needs_review'] and len(answers['long']['value']) <= 255
    assert answers['long']['evidence'][0]['quote'] == quote
    for key in ['edit', 'short']:
        assert answers[key]['value'] == card['answers'][key]['value']

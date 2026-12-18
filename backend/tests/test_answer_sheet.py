import json

from career_agent.answer_sheet import fact_sheet
from career_agent.deck_answers import profile_filename
from career_agent.profile_facts import _replace
from career_agent.store import Store, now


def test_only_active_scoped_facts_and_confirmed_memory_are_sent(tmp_path):
    store = Store(tmp_path)
    scope = 'example'
    with store.db() as db:
        for name in ['old', 'new']:
            _replace(db, scope, dict(category='identity', key='identity.first_name', value=name,
                     source_kind='interview', source_ref='1', quote=name, confidence=1), now())
    store.put(scope, 'apply_answer', 'a', dict(approved_at=now(), question='Which editor?', answer='vim'))
    store.put('other', 'apply_answer', 'b', dict(approved_at=now(), question='Which editor?', answer='nano'))
    store.put(scope, 'settings', 'interview', dict(session=dict(answers=[dict(text='I enjoy testing.')])))
    facts = fact_sheet(store, scope)
    assert facts == fact_sheet(store, scope)
    assert [f['value'] for f in facts] == ['new', 'I enjoy testing.', dict(question='Which editor?', answer='vim')]
    (tmp_path / profile_filename(store, scope)).write_text(json.dumps(dict(first_name='updated')))
    updated = fact_sheet(store, scope)
    assert updated[0]['value'] == 'updated' and updated[0]['id'] != facts[0]['id']
    assert updated[1:] == facts[1:]

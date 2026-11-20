from career_agent.harness import execute
from career_agent.store import Store
from support import discovery_item, read_test_pages
from test_discovery import lead, ScriptedModel


def test_explicit_resume_advances_after_previous_decision_limit(tmp_path):
    store = Store(tmp_path)
    rid = store.enqueue('one', {'mode': 'anthropic', 'source': 'web', 'max_results': 1})
    run = store.claim()
    row = lead()
    checkpoint = {'leads': {row['id']: row}, 'pages': {row['id']: read_test_pages([row])[0]},
                  'searches': 3, 'reads': 3, 'writes': 0, 'step': 8}
    run['payload'].update(discovery_checkpoint=checkpoint, resume_attempts=1)
    model = ScriptedModel([('submit_jobs', {'jobs': [discovery_item(row)]})])
    execute(store, run, model,
            source_loader=lambda *a: (_ for _ in ()).throw(AssertionError('Must reuse evidence')),
            page_reader=lambda *a: (_ for _ in ()).throw(AssertionError('Must reuse evidence')))
    saved = store.runs('one')[0]
    assert saved['status'] == 'completed' and model.calls == 1
    assert saved['discovery_checkpoint']['step'] == 9
    assert saved['discovery_checkpoint']['searches'] == 3
    assert saved['discovery_checkpoint']['reads'] == 3

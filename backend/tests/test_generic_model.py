from career_agent.ats_drafting import Answer, Draft
from career_agent.ats_schema import ApplicationForm, FormField, coverage
from career_agent.generic_model import fill_missing, signature
from career_agent.store import Store

FIELD = FormField(id='generic_0', name='editor', label='Which editor do you use?',
                  type='text', required=True, raw_type='text')
FORM = ApplicationForm(ats='custom', board='careers.example.org', job_id='positions/1',
                       title='Engineer', apply_url='https://careers.example.org/positions/1',
                       source_url='https://careers.example.org/positions/1', fields=[FIELD])
BLANK = Draft(answers={FIELD.id: Answer()}, **coverage(FORM.fields, set()))
PROFILE = dict(full_name='Alex Example', email='alex@example.invalid')


def test_model_fills_a_blank_required_field_and_the_cache_skips_a_second_call(tmp_path):
    store = Store(tmp_path / 'ledger')
    calls = []

    def ask(questions, facts):
        calls.append(questions)
        return {FIELD.id: 'Example Editor'}, dict(input_tokens=20, output_tokens=8,
                                                  cache_creation_input_tokens=0, cache_read_input_tokens=0)

    first = fill_missing(FORM, BLANK, PROFILE, store=store, scope='local', run_id='run-1', ask=ask)
    second = fill_missing(FORM, BLANK, PROFILE, store=store, scope='local', run_id='run-2', ask=ask)
    assert first.answers[FIELD.id].value == 'Example Editor'
    assert first.answers[FIELD.id].needs_review
    assert second.answers[FIELD.id].source == 'model cache'
    assert len(calls) == 1
    with store.db() as db:
        rows = db.execute('SELECT reserved, actual FROM charges ORDER BY rowid').fetchall()
    assert len(rows) == 1
    assert rows[0]['actual'] is not None and rows[0]['actual'] > 0


def test_field_signature_changes_when_the_options_change():
    other = FIELD.model_copy(update={'options': []})
    changed = FIELD.model_copy(update={'label': 'Which editor do you prefer?'})
    assert signature(FIELD) != signature(changed)
    assert signature(FIELD) == signature(other)

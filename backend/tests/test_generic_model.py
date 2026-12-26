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


def test_codex_drafts_only_leftovers_reuses_current_evidence_and_never_charges(monkeypatch, tmp_path):
    import json
    from pathlib import Path
    from subprocess import CompletedProcess
    from career_agent import codex_provider
    from career_agent.deck_answers import label_key
    from career_agent.generic_model import live_model

    store = Store(tmp_path)
    monkeypatch.setenv('CAREER_MODEL_PROVIDER', 'codex')
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '1')
    monkeypatch.setattr(codex_provider.shutil, 'which', lambda _: '/fake/codex')
    monkeypatch.setattr(codex_provider.CodexProvider, 'login', lambda *a, **kw: True)
    calls = []

    def run(command, **options):
        assert command[1] == 'exec'
        prompt = options['input']
        payload = json.loads(json.loads(prompt.split('\n', 1)[1])['messages'][0]['content'])
        calls.append(payload['questions'])
        editor, unknown = payload['questions']
        fact, = payload['facts']
        answers = [dict(field_id=editor['id'], answer=fact['value']['answer'], fact_ids=[fact['id']], derived=False),
                   dict(field_id=unknown['id'], answer='Unsupported', fact_ids=[fact['id']], derived=False)]
        reply = dict(tool='fill_answers', content=json.dumps(dict(answers=answers)))
        Path(command[command.index('-o') + 1]).write_text(json.dumps(reply))
        usage = dict(input_tokens=40, output_tokens=8)
        return CompletedProcess(command, 0, json.dumps(dict(type='turn.completed', usage=usage)))

    monkeypatch.setattr(codex_provider.subprocess, 'run', run)
    email = FIELD.model_copy(update=dict(id='email', label='Email'))
    optional = FIELD.model_copy(update=dict(id='optional', label='Portfolio', required=False))
    unknown = FIELD.model_copy(update=dict(id='extra', label='Where were you born?'))
    fields = [email, FIELD, unknown, optional]
    form = FORM.model_copy(update=dict(fields=fields))
    answers = {f.id: Answer() for f in fields}
    answers[email.id] = Answer(value=PROFILE['email'])
    blank = Draft(answers=answers, **coverage(fields, {'email'}))
    model = live_model(store, 'local', 'run')
    key = label_key('which editor do you use')
    store.put('other', 'apply_answer', key, dict(approved_at='today', question=FIELD.label, answer='Different user'))
    for editor in ('Editor 1', 'Editor 2'):
        store.put('local', 'apply_answer', key, dict(approved_at='today', question=FIELD.label, answer=editor))
        result = fill_missing(form, blank, PROFILE, **model)
        assert result.answered_required == 2
        assert result.answers[FIELD.id].value == editor
        assert result.answers[FIELD.id].needs_review
        assert result.answers['email'].value == PROFILE['email']
        assert not result.answers['extra'].value
        assert not result.answers['optional'].value
        card_field = FIELD.model_copy(update=dict(id='0:' + FIELD.id))
        card = FORM.model_copy(update=dict(fields=[card_field]))
        card_blank = Draft(answers={card_field.id: Answer()}, **coverage(card.fields, set()))
        cached = fill_missing(card, card_blank, PROFILE, **model).answers[card_field.id]
        assert cached.source == 'model cache' and cached.needs_review and cached.value == editor
    assert [[q['id'] for q in questions] for questions in calls] == [[FIELD.id, 'extra']] * 2
    usage = [e['payload'] for e in store.events('local', 'run') if e['kind'] == 'usage']
    assert len(usage) == 2 and all(u['billing'] == 'chatgpt_subscription' and u['provider'] == 'codex' for u in usage)
    with store.db() as db:
        assert db.execute('SELECT count(*) FROM charges').fetchone()[0] == 0
    monkeypatch.setenv('CAREER_ALLOW_LIVE', '0')
    assert live_model(store, 'local', 'run') is None

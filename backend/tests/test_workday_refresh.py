from career_agent import apply_deck as deck
from career_agent.ats_drafting import Answer
from career_agent.ats_schema import FormField
from career_agent.deck_offline import seed
from career_agent.finder.backlog import Backlog
from career_agent.store import Store
from career_agent.workday_offline import seed_workday

SCOPE = 'local-candidate'


def prepare(store):
    deck.enqueue_prep(store, SCOPE, 2, offline=True, refresh=True)
    return deck.execute_deck(store, store.claim())


def test_refresh_exposes_discovered_questions_and_apply_keeps_the_draft(tmp_path):
    store = Store(tmp_path / 'deck-offline')
    Backlog(store, SCOPE)
    seed(store, SCOPE)
    seed_workday(store, SCOPE)
    card = prepare(store)
    assert not card['form']['fields']
    section = 'Application Questions 1'
    key = section + '/q'
    field = FormField(id=key, name='q', raw_type='textarea', type='textarea', section=section,
                      label='What is your desired compensation range?', required=True)
    card['form']['fields'] = [field.model_dump()]
    card['answers'] = {key: Answer().model_dump()}
    with store.db() as db:
        deck.transition(db, SCOPE, card, 'needs_manual')
    refreshed = prepare(store)
    assert [f['id'] for f in refreshed['form']['fields']] == [key]
    with store.db() as db:
        refreshed['answers'][key] = Answer(value='Negotiable', source='salary proposal', needs_review=True).model_dump()
        deck.transition(db, SCOPE, refreshed, 'ready')
    review = deck.cache_prepared_review(store, SCOPE, 2)
    assert review['job']['web_fill_supported']
    assert key in review['review_question_ids']
    answers = {k: review['answers'][k]['value'] for k in review['review_question_ids']}
    accepted = deck.decide(store, SCOPE, 2, action='accept', version=review['version'], live=False,
                           reviewed_snapshot=review['review_snapshot'], reviewed_answers=answers)
    assert accepted['status'] == 'filling'
    assert accepted['workday_saved'][key]['answer']['value'] == answers[key]
    assert accepted['answers'][key]['source'] == 'job_answer'
    assert not accepted['authorized_submit']
    with store.db() as db:
        db.execute("UPDATE runs SET status='failed' WHERE id=?", (accepted['apply_run_id'],))
        accepted['form']['job_id'] = 'different'
        deck.transition(db, SCOPE, accepted, 'needs_manual')
    changed = prepare(store)
    assert not changed['form']['fields'] and not changed['workday_saved']


def test_refresh_resolves_discovered_menu_from_current_posting_and_confirmed_status(tmp_path, monkeypatch):
    from career_agent.ats_schema import ApplicationForm
    from career_agent.deck_answers import ApplyProfile
    from career_agent import workday_fields

    store = Store(tmp_path / 'deck-offline')
    Backlog(store, SCOPE)
    seed(store, SCOPE)
    seed_workday(store, SCOPE)
    card = prepare(store)
    section = 'Application Questions 1'
    key = section + '/work'
    question = FormField(id=key, name='work', raw_type='prompt', type='single_select', section=section,
                         label='Will you now, or in the future, require employer visa sponsorship (e.g., H-1B)?',
                         options=[dict(label='Yes', value='y'), dict(label='No', value='n')], required=True)
    card['workday_questions'] = {key: question.model_dump()}
    profile = dict(visa_sponsorship={'United States': False}, work_authorization={'United States': True})
    facts = {'work_authorization.status': 'us_citizen'}
    monkeypatch.setattr(workday_fields, 'confirmed_criteria', lambda *_: facts)

    def proposed(country):
        form = ApplicationForm.model_validate(card['form']).model_copy(update={'country': country, 'locations': []})
        job = dict(card['job'], location='')
        return deck.prepare_workday_questions(store, SCOPE, card, form, job, profile, ApplyProfile())[key]['value']

    assert proposed('US') == 'n'
    assert not proposed('CA')
    facts.clear()
    assert not proposed('US')

import pytest

from career_agent import apply_deck as deck
from career_agent import deck_browser, generic_walk
from career_agent.deck_offline import seed
from career_agent.finder.backlog import Backlog
from career_agent.store import Store

URL = 'https://careers.example.org/positions/39'
STEPS = """<title>Engineer</title>
<form id=application>
  <section id=one>
    <label>First name<input required></label>
    <label>Email<input type=email required></label>
    <button type=button onclick="one.hidden=true; two.hidden=false">Next</button>
  </section>
  <section id=two hidden>
    <label>Phone<input type=tel required></label>
    <button type=button onclick="two.hidden=true; review.hidden=false">Continue</button>
  </section>
  <section id=review hidden>
    <button type=submit onclick="document.body.textContent='sent'">Submit application</button>
  </section>
</form>"""


@pytest.fixture
def employer(monkeypatch):
    original = deck_browser.open_browser
    state = {'html': STEPS, 'requests': []}

    def open_browser(pw, *, live):
        assert not live
        browser, _ = original(pw, live=False)
        context = browser.new_context(service_workers='block')

        def serve(route):
            state['requests'].append((route.request.method, route.request.url))
            route.fulfill(content_type='text/html; charset=utf-8', body=state['html'])

        context.route('**/*', serve)
        return browser, context

    monkeypatch.setattr(deck_browser, 'open_browser', open_browser)
    monkeypatch.setattr('career_agent.generic_application.socket.getaddrinfo',
                        lambda *a, **kw: [(None, None, None, None, ('8.8.8.8', 443))])
    return state


def prepared(tmp_path, employer):
    store = Store(tmp_path / 'deck-offline')
    scope = 'local-candidate'
    Backlog(store, scope)
    seed(store, scope)
    with store.db() as db:
        db.execute("UPDATE finder_jobs SET posting=json_set(posting,'$.url',?)", (URL,))
    deck.enqueue_prep(store, scope, 1)
    deck.execute_deck(store, store.claim())
    return store, scope, deck.cache_prepared_review(store, scope, 1)


def test_deck_card_lists_every_walker_page_and_apply_stops_at_review(employer, tmp_path, monkeypatch):
    seen = []
    original = generic_walk.walk

    def tracked(*args, **kwargs):
        seen.append(kwargs.get('approved') is not None)
        return original(*args, **kwargs)

    monkeypatch.setattr(generic_walk, 'walk', tracked)
    store, scope, review = prepared(tmp_path, employer)
    labels = [field['label'] for field in review['form']['fields']]
    assert labels == ['First name', 'Email', 'Phone']
    phone = next(field for field in review['form']['fields'] if field['label'] == 'Phone')
    assert review['answers'][phone['id']]['needs_review'] or not review['answers'][phone['id']]['value']
    reviewed = {key: review['answers'][key]['value'] for key in review['review_question_ids']}
    edits = {phone['id']: '3125550142'} if not review['answers'][phone['id']]['value'] else {}
    card = deck.decide(store, scope, 1, action='accept', version=review['version'],
                       reviewed_snapshot=review['review_snapshot'], reviewed_answers=reviewed, edits=edits or None)
    assert card['accepted_at'] and not card['authorized_submit']
    result = deck.execute_deck(store, store.claim())
    assert result['status'] == 'dry_run_filled', result.get('reason')
    assert not result['submit_clicked']
    assert seen and seen[-1] is True
    assert all(method == 'GET' for method, _ in employer['requests'])


@pytest.mark.parametrize('ats,url', [
    ('greenhouse', 'https://job-boards.greenhouse.io/example/jobs/1'),
    ('lever', 'https://jobs.lever.co/demo/id'),
    ('ashby', 'https://jobs.ashbyhq.com/demo/00000000-0000-0000-0000-000000000001'),
])
def test_big_three_stay_off_the_walker(ats, url, monkeypatch, tmp_path):
    from career_agent.ats_drafting import Draft
    from career_agent.ats_schema import ApplicationForm, FormField, coverage, uses_dom

    def boom(*args, **kwargs):
        raise AssertionError('walker used for a dedicated adapter')

    monkeypatch.setattr(generic_walk, 'walk', boom)
    monkeypatch.setattr('career_agent.generic_application.fill_application', boom)
    monkeypatch.setattr('career_agent.generic_application.survey_application', boom)
    assert not uses_dom(ats)
    field = FormField(id='email', name='email', label='Email', type='email', raw_type='email', required=True)
    form = ApplicationForm(ats=ats, board='demo', job_id='1', title='Engineer',
                           source_url=url, apply_url=url, fields=[field])
    draft = Draft(answers={'email': dict(value='alex@example.invalid')}, **coverage(form.fields, {'email'}))
    result = deck_browser.fill_approved(form, draft, {}, {}, 'Example Studio', tmp_path / 'page.png')
    assert result['submit_clicked'] is False
    assert result['status'] == 'needs_manual'


def test_card_retains_model_draft_from_walker_for_approval(employer, tmp_path, monkeypatch):
    employer['html'] = STEPS.replace('Phone<input type=tel required>', 'Which editor do you use?<input required>')
    calls = []

    def ask(questions, facts):
        calls.append([q['label'] for q in questions])
        return {q['id']: 'Example Editor' for q in questions}, {}

    monkeypatch.setattr('career_agent.generic_model.live_model',
                        lambda store, scope, run_id: dict(store=store, scope=scope, run_id=run_id, ask=ask))
    store, scope, review = prepared(tmp_path, employer)
    question = next(field for field in review['form']['fields'] if field['label'] == 'Which editor do you use?')
    answer = review['answers'][question['id']]
    assert answer['needs_review'] and answer['value'] == 'Example Editor'
    assert calls == [['Which editor do you use?']]
    reviewed = {key: review['answers'][key]['value'] for key in review['review_question_ids']}
    deck.decide(store, scope, 1, action='accept', version=review['version'],
                reviewed_snapshot=review['review_snapshot'], reviewed_answers=reviewed)
    result = deck.execute_deck(store, store.claim())
    assert result['status'] == 'dry_run_filled' and not result['submit_clicked']
    assert len(calls) == 1


def test_unresolved_question_is_asked_once_and_stays_visible(employer, tmp_path, monkeypatch):
    employer['html'] = STEPS.replace('Phone<input type=tel required>', 'Which editor do you use?<input required>')
    calls = []

    def ask(questions, facts):
        calls.extend(q['label'] for q in questions)
        return {}, {}

    monkeypatch.setattr('career_agent.generic_model.live_model', lambda *_: dict(ask=ask))
    _, _, review = prepared(tmp_path, employer)
    assert calls == ['Which editor do you use?']
    assert review['missing']

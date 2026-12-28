import pytest

from career_agent import deck_browser
from career_agent.apply_deck import cache_prepared_review, decide, execute_deck
from career_agent.ats_drafting import Answer
from career_agent.ats_schema import ApplicationForm
from test_deck_sensitive_review import ASHBY, AUTH, SCOPE, URL, field, prepare, review, store


@pytest.mark.parametrize('url,live', [(URL, True), (ASHBY, False), ('https://jobs.lever.co/demo/id', True)])
def test_partial_apply_verifies_supplied_fields_and_returns_unanswered_choice(store, url, live, monkeypatch, simulate_submit):
    simulate_submit(live)
    name = field('Name')
    note = field('Note')
    card = prepare(store, url, name, AUTH, note, answers={
        name.id: Answer(value='Pat Example', source='job_answer'),
        note.id: Answer(value='I can share a work sample.', source='job_answer'),
    })
    assert card['partial_fill_supported']
    assert card['missing'] == [[AUTH.id]]
    form = ApplicationForm.model_validate(card['form'])

    def open_browser(pw, *, live, proxy=None):
        assert not live
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(service_workers='block')
        html = f"""<form id="application-form">
            <input name="Name" required>
            <input name="{AUTH.name}" required>
            <input name="Note" required>
            <button type="submit">Submit</button></form>"""
        page = context.new_page()
        page.route('**/*', lambda route: route.fulfill(content_type='text/html', body=html)
                   if route.request.method == 'GET' else route.abort())
        return browser, context

    monkeypatch.setattr(deck_browser, 'open_browser', open_browser)
    accepted = decide(store, SCOPE, 1, action='accept', live=live, **review(card))
    assert accepted['status'] == 'filling' and not accepted['authorized_submit']
    result = execute_deck(store, store.claim(), reader=lambda _: form)
    assert result['status'] == 'needs_you', result['reason']
    assert not result['submit_clicked'] and not store.all(SCOPE, 'submission_attempt')
    refreshed = cache_prepared_review(store, SCOPE, 1)
    assert refreshed['missing_labels'] == [[AUTH.label]]
    assert [(r['id'], r['status']) for r in refreshed['readback']] == [
        (name.id, 'filled'), (AUTH.id, 'blank'), (note.id, 'filled')]
    assert all(row['question'] != AUTH.label for row in store.all(SCOPE, 'apply_answer'))
    approved = decide(store, SCOPE, 1, action='accept', live=live, edits={AUTH.id: 'Yes'}, **review(refreshed))
    assert approved['authorized_submit'] is live and not approved['missing']


def test_partial_apply_still_requires_current_review_and_user_action(store):
    name = field('Name')
    card = prepare(store, URL, name, AUTH, answers={name.id: Answer(value='Pat Example', source='job_answer')})
    stale = dict(review(card), reviewed_snapshot='stale')
    with pytest.raises(ValueError, match='changed'):
        decide(store, SCOPE, 1, action='accept', **stale)
    with pytest.raises(ValueError, match='review'):
        decide(store, SCOPE, 1, action='accept', automatic=True, **review(card))
    assert not store.claim()


def test_missing_free_text_does_not_block_an_answer_edited_on_the_card(store):
    name = field('Name')
    alias = field('List any other names used')
    card = prepare(store, URL, name, alias)
    assert [alias.id] in card['missing']
    accepted = decide(store, SCOPE, 1, action='accept', edits={name.id: 'Pat Example'}, **review(card))
    assert accepted['status'] == 'filling'
    assert accepted['missing'] == [[alias.id]]
    assert accepted['answers'][name.id]['value'] == 'Pat Example'
    assert not accepted['authorized_submit']


@pytest.mark.parametrize('status', ['blank', 'mismatch'])
def test_a_handoff_cannot_hide_a_failed_readback(store, status):
    name, note = field('Name'), field('Note')
    card = prepare(store, URL, name, AUTH, note, answers={
        name.id: Answer(value='Pat Example', source='job_answer'),
        note.id: Answer(value='Please contact me by email.', source='job_answer'),
    })
    decide(store, SCOPE, 1, action='accept', **review(card))

    def fill(*args, **kwargs):
        return dict(status='needs_manual', reason='Readback failed.', readback=[
            dict(id=name.id, status='filled'), dict(id=AUTH.id, status='blank'), dict(id=note.id, status=status)])

    result = execute_deck(store, store.claim(), filler=fill)
    assert result['status'] == 'needs_manual'
    assert result['reason'] == 'Readback failed.'


@pytest.mark.parametrize('status', ['citizen', 'permanent resident'])
def test_missing_status_date_requires_an_edit_before_approval(store, status):
    question = field('List each country where you hold citizenship or permanent residence '
                     'and the date you acquired that status.', 'textarea')
    value = f'United States ({status})'
    card = prepare(store, 'https://jobs.lever.co/demo/id', question, answers={
        question.id: Answer(value=value, source='job_answer')})
    assert card['status'] == 'needs_you'
    assert card['missing'] == [[question.id]]
    assert card['answers'][question.id]['value'] == value
    for edits in ({}, {question.id: value}):
        with pytest.raises(ValueError):
            decide(store, SCOPE, 1, action='accept', edits=edits, **review(card))
    assert not store.claim()
    dated = value + ', June 2020'
    accepted = decide(store, SCOPE, 1, action='accept', edits={question.id: dated}, **review(card))
    assert accepted['status'] == 'filling' and not accepted['missing']
    assert accepted['answers'][question.id]['value'] == dated

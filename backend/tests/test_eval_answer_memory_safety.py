"""Verify on the actual offline Greenhouse control, including its raw select ID."""
from playwright.sync_api import sync_playwright

from career_agent.ats_drafting import Draft
from career_agent.ats_filler import fill_fields, readback
from career_agent.ats_schema import coverage
from career_agent.deck_answers import ApplyProfile, draft_answers, remember_answer
from career_agent.store import Store
from test_ats_filler import replica, serve


def test_approved_answer_readback(tmp_path):
    store = Store(tmp_path)
    _, captured, _ = replica('airbnb')
    target = next(f for f in captured.fields if f.id == 'question_70612837')
    form = captured.model_copy(update={'fields':[target]})
    job = dict(company='Example', url=form.apply_url)
    previous = target.model_copy(update={
        'options':[o.model_copy(update={'value':'old-'+o.value}) for o in reversed(target.options)]})
    with store.db() as db:
        remember_answer(db, 'candidate', previous, job, 'old-761620134', country='Spain', finder_id=1, stamp='2026-12-12T18:00:00Z')
    answers, _ = draft_answers(store, 'candidate', form, job, {}, {}, ApplyProfile())
    assert answers[target.id].value == '761620134'
    draft = Draft(answers=answers, **coverage(form.fields, {target.id}))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        with browser.new_context(service_workers='block') as context:
            requests = serve(context, form)
            page = context.new_page()
            page.goto(form.apply_url)
            result = fill_fields(page, form, draft, {})
            assert not result['submitted'] and not result['failures']
            assert readback(page, form)[0]['raw_value'] == ['761620134']
            assert page.evaluate('!submitClicks && !submitEvents')
            assert requests == [('GET',form.apply_url)]
        browser.close()

from datetime import datetime, timezone
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from career_agent import apply_deck, verification_inbox
from career_agent.api import create_app
from career_agent.ats_schema import ApplicationForm
from career_agent.deck_offline import seed
from career_agent.finder.backlog import Backlog
from career_agent.store import Store
from career_agent.workday_offline import HOST, URL, seed_workday


SCOPE = 'local-candidate'
ROUTE = '/apply-deck/2/handoff'


@pytest.fixture
def application(tmp_path):
    root = tmp_path / 'deck-offline'
    store = Store(root)
    Backlog(store, SCOPE)
    seed(store, SCOPE)
    seed_workday(store, SCOPE)
    apply_deck.enqueue_prep(store, SCOPE, 2, offline=True)
    ready = apply_deck.execute_deck(store, store.claim())
    card = apply_deck.decide(store, SCOPE, 2, action='accept', version=ready['version'])
    store.claim()
    form = ApplicationForm.model_validate(card['form'])
    return store, TestClient(create_app(root)), apply_deck.browser_events(store, SCOPE, card, form)


def test_focus_targets_current_browser_and_is_consumed_once(application):
    store, client, event = application
    event('needs_captcha', can_focus=True)
    paused, = client.get('/apply-deck').json()['pipeline']
    assert paused['handoff']['kind'] == 'focus'
    body = {'id': paused['handoff']['id']}
    assert not event('focus_requested')
    assert client.post(ROUTE, json=body).status_code == 200
    assert event('focus_requested')
    assert not event('focus_requested')
    event('captcha_cleared')
    assert client.post(ROUTE, json=body).status_code == 409
    assert store.get(SCOPE, 'apply_card', 'finder-2')['status'] == 'filling'


@pytest.mark.parametrize('external', [True, False])
def test_workday_verification_with_gmail_disconnected(application, monkeypatch, external):
    store, client, event = application
    link = f'https://{HOST}/en-US/Careers/verifyEmail?ticket=fixture-token'
    replies = []

    def respond(_):
        paused, = client.get('/apply-deck').json()['pipeline']
        assert paused['handoff']['kind'] == 'link'
        body = {'id': paused['handoff']['id'], 'value': link}
        replies.append(body)
        assert client.post(ROUTE, json=dict(body, value=link.replace(HOST, 'other.invalid'))).status_code == 409
        if not external:
            assert client.post(ROUTE, json=body).status_code == 200

    monkeypatch.setattr(verification_inbox, 'sleep', respond)
    event('needs_email_verification')
    inbox = verification_inbox.VerificationInbox(store.app_path.parent, event=event)
    value, reason = inbox.workday(urlsplit(URL), datetime.now(timezone.utc), pending=lambda: not external or not replies)
    assert value == (None if external else link)
    assert len(replies) == 1
    assert client.post(ROUTE, json=replies[0]).status_code == 409
    assert not list(store.app_path.parent.glob('private/verify-*'))
    assert link not in repr(store.all(SCOPE, 'application')) + repr(store.all(SCOPE, 'apply_card'))

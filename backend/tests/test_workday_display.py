import os
import re
import shutil
import sys

import pytest

from career_agent import deck_workday
from career_agent.ats_schema import ApplicationForm
from career_agent.deck_offline import seed
from career_agent.finder.backlog import Backlog
from career_agent.store import Store
from career_agent.workday_offline import URL, local_wizard


@pytest.mark.parametrize('hidden', [True, False, None])
@pytest.mark.timeout(30)
def test_workday_captcha_without_desktop(tmp_path, monkeypatch, hidden):
    if hidden is None and sys.platform != 'linux':
        pytest.skip('Linux worker only')
    if hidden is not False and not all(shutil.which(tool) for tool in ('xvfb-run', 'Xvfb', 'xauth')):
        pytest.skip('Needs xvfb-run')
    scope = 'local-candidate'
    store = Store(tmp_path / 'deck-offline')
    Backlog(store, scope)
    seed(store, scope)
    monkeypatch.setenv('CAREER_WORKDAY_DRAFT_ONLY', '1')
    if hidden is None:
        monkeypatch.delenv('CAREER_WORKDAY_XVFB', raising=False)
    else:
        monkeypatch.setenv('CAREER_WORKDAY_XVFB', '1' if hidden else '0')
    monkeypatch.setattr(deck_workday, 'DRAFT_AUTH_PACING_MS', 0)
    monkeypatch.setattr(deck_workday, 'CHALLENGE_WAIT_S', .1)
    monkeypatch.delenv('DISPLAY', raising=False)
    monkeypatch.delenv('WAYLAND_DISPLAY', raising=False)
    card = dict(job=dict(employer_url=URL), status='filling', accepted_at='fixture', workday_draft_only=True)
    monkeypatch.setenv('TMPDIR', str(tmp_path))

    events = []

    def event(note, *, reason):
        events.append(note)
        if not hidden:
            assert 'No browser window' in reason
            return
        assert 'DISPLAY' not in os.environ
        assert re.search(r'display :\d+', reason)
        assert 'XAUTHORITY' not in reason
        assert list(tmp_path.glob('xvfb-run.*/Xauthority'))
        raise ValueError('Stop at the local challenge.')

    html = '<h1>CAPTCHA required</h1>'
    if hidden is not False:
        html += '''<script>if (navigator.userAgent.includes('HeadlessChrome'))
                    document.body.innerText = 'This job is no longer available';</script>'''
    with local_wizard(html=html) as (url, requests):
        form = ApplicationForm(ats='workday', board='Careers', job_id='Sample-City/Engineer_J42',
                               title='Engineer', apply_url=url, source_url=URL, fields=[])
        result = deck_workday.fill_workday(store, scope, card, form, tmp_path / 'shot.png', event, None)
        assert events == ['needs_captcha']
        if hidden:
            assert result['reason'] == 'Stop at the local challenge.'
        else:
            assert result['status'] == 'needs_manual'
            assert 'CAPTCHA' in result['reason'] and 'CAREER_' not in result['reason']
        assert not result['submit_clicked'] and all(method == 'GET' for method, _ in requests)
    assert not list(tmp_path.glob('xvfb-run.*'))


@pytest.mark.parametrize('live,setting', [(True, None), (True, '0'), (False, '1')])
def test_workday_inherits_display_by_default_and_offline(monkeypatch, live, setting):
    monkeypatch.delenv('CAREER_WORKDAY_XVFB', raising=False)
    monkeypatch.setenv('DISPLAY', ':987')
    if setting:
        monkeypatch.setenv('CAREER_WORKDAY_XVFB', setting)
    with deck_workday.workday_display(live) as env:
        assert env is None


def test_missing_xvfb_never_falls_back_to_desktop(monkeypatch, tmp_path):
    monkeypatch.setenv('CAREER_WORKDAY_XVFB', '1')
    monkeypatch.setenv('PATH', str(tmp_path))
    with pytest.raises(ValueError, match='xvfb-run'):
        with deck_workday.workday_display(True):
            pytest.fail('The worker must stop before opening a browser.')


def test_review_permits_only_challenge_writes_and_subframes():
    from types import SimpleNamespace
    from urllib.parse import urlsplit
    from unittest.mock import MagicMock

    from career_agent.workday_guard import WorkdayGuard

    page = MagicMock()
    form = ApplicationForm(ats='workday', board='Careers', job_id='Sample-City/Engineer_J42',
                           title='Engineer', apply_url=URL, source_url=URL, fields=[])
    guard = WorkdayGuard(page.context, page, form)
    guard.locked = True
    widget = urlsplit('https://challenges.cloudflare.com/cdn-cgi/challenge-platform/test')
    frame = SimpleNamespace(method='GET', is_navigation_request=lambda: True, frame=object())
    post = SimpleNamespace(method='POST', is_navigation_request=lambda: False)
    assert guard.permitted(frame, widget) and guard.permitted(post, widget)
    frame.frame = page.main_frame
    assert not guard.permitted(frame, widget)
    assert not guard.permitted(post, widget._replace(netloc='example.invalid'))
    assert not guard.permitted(post, widget._replace(path='/other'))
    assert not guard.permitted(post, guard.origin._replace(path='/wday/cxs/example/jobapplication/fixture/address'))


def test_worker_without_xvfb_keeps_existing_browser_fallback(monkeypatch, tmp_path):
    for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'CAREER_WORKDAY_XVFB'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('PATH', str(tmp_path))
    with deck_workday.workday_display(True) as env:
        assert env is None

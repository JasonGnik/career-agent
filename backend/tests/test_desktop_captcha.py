import pytest

from career_agent import challenge, deck_browser
from career_agent.ats_drafting import Draft
from career_agent.ats_schema import parse_posting
from career_agent.deck_offline import fixture_schema, local_form


@pytest.mark.parametrize('platform', ['darwin', 'win32'])
def test_packaged_browser_without_linux_display(monkeypatch, platform):
    monkeypatch.setattr(challenge.sys, 'platform', platform)
    monkeypatch.setenv('CAREER_DESKTOP', '1')
    monkeypatch.delenv('DISPLAY', raising=False)
    monkeypatch.delenv('WAYLAND_DISPLAY', raising=False)
    assert deck_browser.browser_mode(live=True)['headed']
    assert not deck_browser.browser_mode(live=False)['headed']


@pytest.mark.parametrize('action', ['solve', 'timeout', 'close'])
def test_submit_challenge(tmp_path, monkeypatch, simulate_submit, action):
    monkeypatch.setenv('CAREER_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('CAREER_DESKTOP', '1')
    simulate_submit()
    monkeypatch.setattr(deck_browser, 'CHALLENGE_WAIT_S', .5)
    if action == 'timeout':
        monkeypatch.setenv('CAREER_CAPTCHA_WAIT_MS', '500')
    launch = deck_browser.open_browser
    events = []
    pages = []

    def open_browser(pw, *, live, proxy=None):
        browser, context = launch(pw, live=live, proxy=proxy)
        pages.extend(context.pages)
        context.add_init_script("""document.addEventListener('submit', e => {
            e.preventDefault();
            e.stopImmediatePropagation();
            document.body.insertAdjacentHTML('beforeend',
                '<iframe title="reCAPTCHA challenge"></iframe><button id="solve">Complete test check</button>');
            document.querySelector('#solve').onclick = () => {
                document.querySelector('iframe').remove();
                send();
                send().catch(() => {});
            };
        }, true)""")
        return browser, context

    monkeypatch.setattr(deck_browser, 'open_browser', open_browser)

    def event(note, *, reason=''):
        events.append(note)
        if note == 'needs_captcha':
            assert 'CAREER_' not in reason
            page, = pages
            assert page.locator('#first').input_value() == 'Example'
            if challenge.desktop_browser():
                assert 'continue automatically' in reason
            if action == 'solve':
                page.locator('#solve').click()
            elif action == 'close':
                page.close()

    form = fixture_schema(parse_posting('https://job-boards.greenhouse.io/example/jobs/1'))
    draft = Draft(answers={'first': {'value': 'Example'}, 'resume': {'value': None}},
                  field_coverage=1, required_fields=1, answered_required=1)
    with local_form('ashby') as (url, activity):
        form = form.model_copy(update={'ats': 'ashby', 'apply_url': url})
        result = deck_browser.fill_approved(form, draft, {}, {}, 'Example Studio', tmp_path / 'shot.png',
                                            authorized=True, event=event)
    assert result['submit_clicked'], result['reason']
    if action == 'solve':
        assert result['status'] == 'submitted', result['reason']
        assert events == ['needs_captcha', 'captcha_cleared']
        assert activity == ['click', 'POST']
    else:
        assert result['status'] == 'needs_manual'
        assert ('Time ran out' if action == 'timeout' else 'browser closed') in result['reason']
        assert events == ['needs_captcha']
        assert activity == ['click']

"""No-network browser regressions: batched cursors, freshness, identity and allowances."""
from datetime import datetime, timedelta, timezone
import pytest
from career_agent import browser_source as browser
from test_browser_source import fake_browser, card, search_snapshot, semantic_snapshot, posting_snapshot


def test_allowance_extension_is_explicit_monotonic_and_preserves_block(fake_browser):
    store, calls, _ = fake_browser
    browser.search_leads('PM', {}, store, 'one', 'run')
    root = browser._root(store); state = browser._read_state(root)
    state['blocked'] = 'Existing access warning'; browser._save_state(root, state)
    result = browser.authorize_allowance(store, search_limit=12, posting_read_limit=76, reason='User approved next testing milestone')
    assert result['searches_used'] == 1 and result['blocked'] == 'Existing access warning'
    assert browser.browser_status(store)['search_limit'] == 12
    assert len(browser._read_state(root)['allowance_history']) == 1 and len(calls) == 1
    with pytest.raises(ValueError): browser.authorize_allowance(store, search_limit=4, posting_read_limit=16, reason='Reset')
    with pytest.raises(ValueError): browser.authorize_allowance(store, search_limit=12, posting_read_limit=76, reason='')


def test_one_results_page_yields_three_batches_without_another_navigation(fake_browser, monkeypatch):
    store, calls, _ = fake_browser
    def nav(page, url):
        calls.append(url)
        return {**search_snapshot(), 'url': url, 'cards': [card(str(4481415273+i)) for i in range(25)]}
    monkeypatch.setattr(browser, '_navigate', nav)
    first, _ = browser.search_leads('PM', {}, store, 'one', 'run')
    cursor = browser.search_progress(store, 'PM', {})['next_cursor']
    root = browser._root(store); state = browser._read_state(root)
    state['searches'] = browser.MAX_SEARCHES; browser._save_state(root, state)
    second, _ = browser.search_leads('PM', {}, store, 'one', 'run', cursor=cursor)
    cursor2 = browser.search_progress(store, 'PM', {}, cursor)['next_cursor']
    third, _ = browser.search_leads('PM', {}, store, 'one', 'run', cursor=cursor2)
    assert [len(x) for x in (first, second, third)] == [10, 10, 5]
    assert len({r['id'] for r in first+second+third}) == 25 and len(calls) == 1
    assert browser.search_progress(store, 'PM', {}, cursor2)['source_exhausted']
    assert browser.search_leads('PM', {}, store, 'one', 'retry', cursor=cursor)[0] == second
    with pytest.raises(ValueError): browser.search_leads('PM', {'salary_min': 90000}, store, 'one', 'run', cursor=cursor)
    with pytest.raises(ValueError): browser.search_leads('PM', {}, store, 'one', 'run', cursor='invented:10')


def test_criteria_scoping_and_expired_search_refresh(fake_browser):
    store, calls, _ = fake_browser
    prefs = {'salary_min': 90000}
    browser.search_leads('PM', prefs, store, 'one', 'run')
    assert browser.cached_leads(store, prefs)
    assert not browser.cached_leads(store, {'salary_min': 100000})
    root = browser._root(store); state = browser._read_state(root)
    expired = (datetime.now(timezone.utc)-timedelta(hours=2)).isoformat()
    for row in state['observed'].values(): row['observed_at'] = expired
    state['search_cache'][browser._search_key('PM', prefs)]['observed_at'] = expired
    browser._save_state(root, state)
    assert not browser.cached_leads(store, prefs)
    browser.search_leads('PM', prefs, store, 'one', 'new')
    assert len(calls) == 2


def test_expired_page_is_not_returned_as_fresh_when_allowance_exhausted(fake_browser):
    store, _, _ = fake_browser
    rows, _ = browser.search_leads('PM', {}, store, 'one', 'run')
    browser.read_postings(rows, store, 'one', 'run')
    root = browser._root(store); state = browser._read_state(root)
    state['posting_reads'] = browser.MAX_POSTING_READS
    state['page_cache'][rows[0]['id']]['observed_at'] = (datetime.now(timezone.utc)-timedelta(days=2)).isoformat()
    browser._save_state(root, state)
    page = browser.read_postings(rows, store, 'one', 'next')[0]
    assert page['read_status'] == 'budget_skipped'
    assert browser.browser_status(store)['cached_readable_count'] == 0


@pytest.mark.parametrize('initial_selection', [True, False])
def test_panel_click_uses_observed_card_and_waits_for_matching_identity(monkeypatch, initial_selection):
    clicked = []
    foregrounded = []
    class Locator:
        def count(self): return 1
        def click(self, **kwargs):
            assert foregrounded == []
            clicked.append(kwargs)
    class Page:
        url = browser.search_url('PM', {})
        def bring_to_front(self): foregrounded.append(True)
        def evaluate(self, script): return {**search_snapshot(), 'selected_job_id': '1111111111' if initial_selection else None, 'title': 'Old job' if initial_selection else ''}
        def locator(self, selector):
            assert card()['url'] in selector
            return Locator()
        def goto(self, *a, **kw): pytest.fail('Panel selection must not navigate')
    def wait(page, **kwargs):
        assert kwargs['expected_id'] == '4481415273' and kwargs['expected_title'] == card()['title']
        return {'selected_job_id': '4481415273'}
    monkeypatch.setattr(browser, '_wait_posting_snapshot', wait)
    result = browser._navigate(Page(), card()['url'])
    assert result['read_method'] == 'search_detail_panel' and len(clicked) == 1
    assert not result['browser_foregrounded']


@pytest.mark.parametrize('failure', ['wrong_id', 'wrong_title', 'old_content'])
def test_panel_race_never_attributes_stale_description_to_selected_job(monkeypatch, failure):
    clock = [0.0]
    monkeypatch.setattr(browser.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(browser.time, 'sleep', lambda seconds: clock.__setitem__(0, clock[0]+seconds))
    snapshot = semantic_snapshot()
    snapshot['selected_job_id'] = '4481415273' if failure != 'wrong_id' else '9999999999'
    title = snapshot['title'] if failure != 'wrong_title' else 'Another job'
    old = posting_snapshot()['description'] if failure == 'old_content' else None
    class Page:
        def evaluate(self, script): return snapshot.copy()
    result = browser._wait_posting_snapshot(Page(), expected_id='4481415273', expected_title=title, previous_content=old)
    assert result['identity_mismatch'] and not result['description'] and not result['closure_text']
    assert result['posting_diagnostics']['status'] == 'timeout' and clock[0] == 12


def test_next_page_clicks_only_observed_control_and_allows_selected_id_change(monkeypatch):
    before = {**search_snapshot(), 'next_control': {'kind': 'button', 'label': 'Next'}}
    after = {**search_snapshot(), 'cards': [card('5555555555')]}
    class Page:
        url = browser.search_url('PM', {})+'&currentJobId=4481415273'
        clicked = False
        foregrounded = False
        def bring_to_front(self): self.foregrounded = True
        def evaluate(self, script): return after if self.clicked else before
        def get_by_role(self, role, **kwargs):
            assert role == 'button' and kwargs == {'name': 'Next', 'exact': True}
            return self
        def count(self): return 1
        def click(self, **kwargs):
            assert not self.foregrounded and kwargs == {'timeout': 10000, 'no_wait_after': True}
            self.clicked = True
        def goto(self, *a, **kw): pytest.fail('Do not invent a pagination URL')
    monkeypatch.setattr(browser, '_wait_search_stable', lambda page: {'status': 'stable'})
    page = Page(); result = browser._next_page(page, browser.search_url('PM', {}))
    assert page.clicked and result['cards'][0]['url'] == card('5555555555')['url']
    assert not result['browser_foregrounded']
    with pytest.raises(browser.BrowserStop): browser._next_page(page, browser.search_url('Different role', {}))


def test_modern_card_click_targets_unique_observed_button_and_waits_independently(monkeypatch):
    snapshot = search_snapshot()
    snapshot['cards'] = [{'componentkey': 'job-card-component-ref-4481366179', 'role': 'button',
                          'title': 'Forward Deployed Engineer', 'company': 'Kaya AI', 'text': 'Observed card'}]
    clicked = []
    foregrounded = []
    class Card:
        def count(self): return 1
        def click(self, **kwargs):
            assert foregrounded == []
            clicked.append(kwargs)
    class Page:
        url = browser.search_url('implementation', {})
        def bring_to_front(self): foregrounded.append(True)
        def evaluate(self, script): return snapshot
        def locator(self, selector):
            assert selector == 'div[role="button"][componentkey="job-card-component-ref-4481366179"]'
            return Card()
    def wait(page, **kwargs):
        assert kwargs['expected_id'] == '4481366179' and kwargs['expected_title'] == 'Forward Deployed Engineer'
        return {'selected_job_id': '4481366179', 'title': 'Forward Deployed Engineer'}
    monkeypatch.setattr(browser, '_wait_posting_snapshot', wait)
    result = browser._try_select_posting(Page(), 'https://www.linkedin.com/jobs/view/4481366179/')
    assert result['read_method'] == 'search_detail_panel'
    assert clicked == [{'timeout': 10000, 'no_wait_after': True}]


@pytest.mark.parametrize('badge_link', [False, True])
def test_modern_selected_title_link_isolates_detail_panel_from_result_cards(badge_link):
    import json, shutil, subprocess
    node = shutil.which('node')
    if not node: pytest.skip('Node unavailable')
    script = 'const badgeLink = '+json.dumps(badge_link)+';'+r'''
const title = 'Customer Solutions & Integrations Specialist';
const about = {innerText:'About the job',compareDocumentPosition:()=>2};
const company = {href:'https://www.linkedin.com/company/example/',innerText:'Example',getAttribute:()=>null,querySelector:()=>null};
const titleLink = {href:'https://www.linkedin.com/jobs/view/4478154748/?trackingId=observed',innerText:badgeLink?'Remote':title+' (Verified job)\n'+title,closest:()=>null,getAttribute:()=>null,querySelector:()=>null};
const pane = {innerText:'Example\n'+title+'\nChicago · 3 weeks ago\nRemote\nFull-time\nAbout the job\nResponsibilities: coordinate customer onboarding. Requirements: technical implementation experience.',querySelector:()=>null,
 querySelectorAll:selector=>selector.includes('/company/')?[company]:selector.includes('/jobs/view/')?[titleLink]:selector.includes('h1,h2')?[about]:[]};
const wrapper = {parentElement:pane,querySelector:()=>null,querySelectorAll:()=>[]}; titleLink.parentElement=wrapper;
const main = {tagName:'MAIN',getAttribute:()=>null,innerText:'Wrong result-card salary and title\n'+pane.innerText,querySelector:()=>null,
 querySelectorAll:selector=>selector.startsWith('a[')?[titleLink]:[]}; pane.parentElement=main;
globalThis.document={querySelector:selector=>selector.startsWith('[aria-label="Primary content"')?main:null,querySelectorAll:()=>[],getElementById:()=>null};
globalThis.location={href:'https://www.linkedin.com/jobs/search-results/?currentJobId=4478154748&keywords=implementation'};
globalThis.Node={DOCUMENT_POSITION_PRECEDING:2};
const snapshot = ''' + browser.SNAPSHOT_JS + r''';process.stdout.write(JSON.stringify(snapshot()));
'''
    result = subprocess.run([node, '-e', script], capture_output=True, text=True, check=True)
    snapshot = json.loads(result.stdout)
    assert snapshot['selected_job_id'] == '4478154748'
    assert snapshot['title'] == ''  # No arbitrary self-link establishes a title.
    assert snapshot['detail_scope_isolated']
    assert 'Wrong result-card' not in snapshot['surface_text']
    _, enriched = browser.enrich_posting_snapshot(snapshot, {'title': 'Customer Solutions & Integrations Specialist'})
    assert enriched['title'] == 'Customer Solutions & Integrations Specialist'
    assert 'technical implementation experience' in enriched['description']


def test_verification_badge_normalization_preserves_role_words():
    row = browser.parse_search_snapshot({'cards': [{**card(), 'title': 'Project Manager (Verified job)'}]})[0]
    assert row['title'] == 'Project Manager'
    assert browser.observed_title('Forward Deployed Engineer (Verified job)\nForward Deployed Engineer ') == 'Forward Deployed Engineer'
    assert browser.observed_title('Verified Systems Engineer') == 'Verified Systems Engineer'
    assert browser._same_title('Forward Deployed Engineer (Verified job)\nForward Deployed Engineer', 'Forward Deployed Engineer')


def test_already_selected_verified_job_reuses_panel_without_click(monkeypatch):
    snapshot = {**search_snapshot(), 'selected_job_id': '4481415273', 'title': card()['title']}
    snapshot['cards'] = [{**card(), 'title': card()['title'] + ' (Verified job)'}]
    focused = []
    class Page:
        url = browser.search_url('PM', {})+'&currentJobId=4481415273'
        def evaluate(self, script): return snapshot
        def bring_to_front(self): focused.append(True)
        def locator(self, *a): pytest.fail('Already selected matching panel needs no click')
        def goto(self, *a, **kw): pytest.fail('Already selected matching panel needs no navigation')
    def wait(page, **kwargs):
        assert kwargs == {'expected_id': '4481415273', 'expected_title': card()['title']}
        return snapshot
    monkeypatch.setattr(browser, '_wait_posting_snapshot', wait)
    result = browser._try_select_posting(Page(), card()['url'])
    assert result['selection_reused'] and not result['browser_foregrounded'] and focused == []


def test_badge_parser_revision_refreshes_cached_unreadable_panel():
    from career_agent.store import now
    page = {'read_status': 'unreadable', 'extractor_version': 7, 'observed_at': now()}
    assert browser.EXTRACTOR_VERSION > page['extractor_version']
    assert 'Source-isolation' in browser._cache_refresh_reason(page)


@pytest.mark.parametrize('matching_title', [True, False])
@pytest.mark.parametrize('badge', ['Remote', '$100K/yr - $150K/yr', 'A previously unseen badge'])
def test_standalone_badge_link_cannot_replace_visible_job_title(fake_browser, monkeypatch, matching_title, badge):
    store, _, _ = fake_browser
    rows, _ = browser.search_leads('PM', {}, store, 'one', 'run')
    title = rows[0]['title'] if matching_title else 'Completely Different Role'
    snapshot = {**semantic_snapshot(), 'title': badge,
                'surface_text': 'Eliza\n'+title+'\nUnited States · 2 days ago\nRemote\nFull-time\nAbout the job\n'+posting_snapshot()['description']}
    monkeypatch.setattr(browser, '_navigate', lambda *a: snapshot)
    page = browser.read_postings(rows, store, 'one', 'run')[0]
    if matching_title:
        assert page['read_status'] == 'page_checked' and page['title'] == rows[0]['title']
    else:
        assert page['read_status'] == 'unreadable' and 'header title' in page['rejection_reason']
        assert browser._read_state(browser._root(store))['observed'][rows[0]['id']]['title'] == rows[0]['title']


def test_title_parser_refreshes_only_unreadable_v9_pages():
    from career_agent.store import now
    page = {'extractor_version': 9, 'observed_at': now(), 'read_status': 'page_checked'}
    assert browser._cache_refresh_reason(page) is None
    assert 'title parser' in browser._cache_refresh_reason({**page, 'read_status': 'unreadable'})
    assert 'Source-isolation' in browser._cache_refresh_reason({**page, 'extractor_version': 8})


def test_result_card_title_cannot_verify_unisolated_detail_header():
    snapshot = {**semantic_snapshot(), 'url': browser.search_url('PM', {}), 'detail_scope_isolated': False,
        'surface_text': card()['title']+'\nExample result card\nUnrelated Selected Role\nAbout the job\n'+posting_snapshot()['description']}
    metadata, _ = browser.enrich_posting_snapshot(snapshot, card())
    assert metadata['title'] == ''


def test_discovery_preserves_application_entry_allowance(fake_browser):
    store,calls,_=fake_browser
    leads,_=browser.search_leads('PM',{},store,'one','run')
    root=browser._root(store);state=browser._read_state(root)
    state['posting_reads']=browser.MAX_POSTING_READS-2;browser._save_state(root,state)
    before=len(calls)
    pages=browser.read_postings(leads[:1],store,'one','run',reserve_posting_reads=2)
    assert pages[0]['read_status']=='budget_skipped'
    assert len(calls)==before
    assert browser.browser_status(store)['posting_reads_used']==browser.MAX_POSTING_READS-2

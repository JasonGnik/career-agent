"""Pure fixtures and fake sessions only; never connects to any browser."""
from contextlib import contextmanager
import json
import shutil
import subprocess
from pathlib import Path
import threading
from urllib.parse import parse_qs, urlsplit

import pytest
from career_agent import browser_source as browser
from career_agent.store import Store


def card(id='4481415273'):
    return {'url': f'https://www.linkedin.com/jobs/view/{id}/?trackingId=example',
            'title': 'Associate Project Manager', 'company': 'Example Inc',
            'location': 'Chicago, Illinois (Remote)',
            'text': 'Associate Project Manager\nExample Inc\nChicago, Illinois (Remote)\n2 days ago'}


def search_snapshot():
    return {'url': 'https://www.linkedin.com/jobs/search/?keywords=project+manager', 'cards': [card()], 'has_job_surface': True}


def posting_snapshot():
    text = 'Responsibilities: manage operational projects, timelines and stakeholder communication. Requirements include two years of project coordination experience and a collaborative approach to delivery.'
    return {'url': card()['url'], 'title': card()['title'], 'description': text,
            'posting_text': card()['title'] + '\n' + text}


@pytest.fixture
def fake_browser(tmp_path, monkeypatch):
    store = Store(tmp_path)
    calls, sleeps = [], []
    @contextmanager
    def fake_page(connection): yield object()
    monkeypatch.setattr(browser, '_connection', lambda root: {'endpoint': browser.ENDPOINT})
    monkeypatch.setattr(browser, '_browser_page', fake_page)
    monkeypatch.setattr(browser.time, 'time', lambda: 100)
    monkeypatch.setattr(browser.time, 'sleep', sleeps.append)
    def navigate(page, url):
        calls.append(url)
        return search_snapshot() if '/jobs/search/' in url else posting_snapshot()
    monkeypatch.setattr(browser, '_navigate', navigate)
    return store, calls, sleeps


def test_search_routes_filters_to_job_board_without_stuffing_keywords():
    url = browser.search_url('project manager', {'location': 'Chicago', 'remote': 'preferred',
        'workplace_types': ['remote'], 'experience_levels': ['entry', 'associate'],
        'employment_types': ['contract', 'full_time'], 'posted_within_days': 30, 'radius_miles': 25,
        'salary_min': 90000})
    parsed = urlsplit(url); params = parse_qs(parsed.query)
    assert parsed.hostname == 'www.linkedin.com' and parsed.path == '/jobs/search/'
    assert params['keywords'] == ['project manager']
    assert params['f_WT'] == ['2'] and params['f_E'] == ['2,3']
    assert params['f_JT'] == ['C,F'] and params['f_TPR'] == ['r2592000']
    assert params['distance'] == ['25'] and '90000' not in url
    assert 'f_WT' not in browser.search_url('PM', {'remote': 'preferred'})


def test_parse_cards_preserves_observed_urls_and_deduplicates_linkedin_identity():
    snapshot = search_snapshot()
    snapshot['cards'] += [{**card(), 'url': 'https://uk.linkedin.com/jobs/view/associate-pm-4481415273/'},
        {**card(), 'url': 'https://www.linkedin.com/in/recruiter'},
        {**card(), 'url': 'https://linkedin.com.evil.example/jobs/view/4481415273/'},
        {**card(), 'url': 'https://user:pass@www.linkedin.com/jobs/view/4481415273/'}]
    rows = browser.parse_search_snapshot(snapshot)
    assert len(rows) == 1 and rows[0]['url'] == card()['url']
    assert rows[0]['remote_status'] == 'remote' and rows[0]['company'] == 'Example Inc'
    assert rows[0]['source'] == 'linkedin_browser'


def test_observed_component_card_ids_produce_explicit_canonical_provenance():
    snapshot = {'url': 'https://www.linkedin.com/jobs/search-results/?keywords=AI', 'cards': [
        {'componentkey': 'job-card-component-ref-4481378367', 'role': 'button', 'title': 'Forward Deployed Specialist', 'company': 'Elios AI', 'location': 'Chicago, IL (Remote)', 'text': 'Forward Deployed Specialist\nElios AI\nChicago, IL (Remote)'},
        {'componentkey': 'job-card-component-ref-4479798880', 'role': 'button', 'title': 'AI Solutions Implementation Specialist', 'company': 'Loftware', 'location': 'United States (Remote)'},
        {'componentkey': 'job-card-component-ref-4481378367-invented', 'role': 'button', 'title': 'Invalid'},
        {'componentkey': 'job-card-component-ref-9999999999', 'role': 'presentation', 'title': 'Nested duplicate'},
    ]}
    rows = browser.parse_search_snapshot(snapshot)
    assert len(rows) == 2
    assert rows[0]['url'] == 'https://www.linkedin.com/jobs/view/4481378367/'
    assert rows[0]['url_provenance'] == 'observed_card_id' and rows[0]['observed_card_id'] == '4481378367'
    assert rows[0]['company'] == 'Elios AI' and rows[0]['remote_status'] == 'remote'
    assert all(r['native_filter_application'] == 'unconfirmed' for r in rows)


@pytest.mark.parametrize('snapshot', [
    {'url': 'https://www.linkedin.com/checkpoint/challenge'},
    {'url': 'https://www.linkedin.com/login'},
    {'url': 'https://www.linkedin.com/jobs/search/', 'challenge_visible': True},
    {'url': 'https://www.linkedin.com/jobs/search/', 'notices': 'Your account is temporarily restricted'},
])
def test_challenge_signals_stop_without_attempting_bypass(snapshot):
    assert browser.challenge_reason(snapshot)


def test_search_and_page_cache_persist_across_runs_and_do_not_spend_actions(fake_browser):
    store, calls, sleeps = fake_browser
    rows, failures = browser.search_leads('project manager', {}, store, 'one', 'run1')
    pages = browser.read_postings(rows, store, 'one', 'run1')
    assert not failures and pages[0]['read_status'] == 'page_checked'
    rows2, _ = browser.search_leads('project manager', {}, store, 'one', 'run2')
    assert browser.read_postings(rows2, store, 'one', 'run2') == pages
    assert len(calls) == 2 and sleeps == [5]
    status = browser.browser_status(store)
    assert status['searches_used'] == status['posting_reads_used'] == 1
    assert not store.run_cost('one', 'run1')['charges']
    assert any(e['kind'] == 'browser_request' for e in store.events('one', 'run1'))


def test_only_observed_exact_job_urls_can_be_read(fake_browser):
    store, calls, _ = fake_browser
    rows, _ = browser.search_leads('PM', {}, store, 'one', 'run')
    for altered in [{**rows[0], 'url': 'https://www.linkedin.com/messaging/'},
                    {**rows[0], 'url': card('9999999999')['url']}, {**rows[0], 'id': 'guessed'}]:
        with pytest.raises(ValueError, match='observed'):
            browser.read_postings([altered], store, 'one', 'run')
    assert len(calls) == 1


def test_search_limit_is_shared_across_runs_and_scopes(fake_browser):
    store, calls, _ = fake_browser
    for i in range(browser.MAX_SEARCHES): browser.search_leads(f'PM {i}', {}, store, f'user{i}', f'run{i}')
    with pytest.raises(browser.BrowserStop, match='limit reached') as error:
        browser.search_leads('another query', {}, store, 'other', 'run4')
    assert error.value.reason == 'browser_limit' and len(calls) == browser.MAX_SEARCHES
    assert browser.browser_status(store)['searches_used'] == browser.MAX_SEARCHES


def test_posting_limit_prevents_navigation(fake_browser):
    store, calls, _ = fake_browser
    rows, _ = browser.search_leads('PM', {}, store, 'one', 'run')
    root = browser._root(store); state = browser._read_state(root)
    state['posting_reads'] = browser.MAX_POSTING_READS; browser._save_state(root, state)
    pages = browser.read_postings(rows, store, 'one', 'run')
    assert pages[0]['read_status'] == 'budget_skipped'
    assert len(calls) == 1


def test_challenge_is_sticky_across_new_calls_and_new_store_instances(fake_browser, monkeypatch):
    store, _, _ = fake_browser
    calls = []
    def blocked(page, url):
        calls.append(url)
        return {'url': 'https://www.linkedin.com/checkpoint/challenge'}
    monkeypatch.setattr(browser, '_navigate', blocked)
    with pytest.raises(browser.BrowserStop): browser.search_leads('PM', {}, store, 'one', 'run')
    other = Store(store.app_path.parent)
    with pytest.raises(browser.BrowserStop): browser.search_leads('operations', {}, other, 'one', 'run2')
    assert len(calls) == 1 and browser.browser_status(other)['blocked']


def test_one_worker_lock_prevents_simultaneous_actions(fake_browser):
    store, calls, _ = fake_browser
    errors = []
    with browser._locked(store):
        def attempt():
            try: browser.search_leads('PM', {}, store, 'one', 'run')
            except browser.BrowserStop as error: errors.append(error.reason)
        thread = threading.Thread(target=attempt); thread.start(); thread.join(timeout=2)
        assert not thread.is_alive()
    assert errors == ['browser_busy'] and calls == []


def test_connection_requires_owned_profile_and_local_endpoint(tmp_path, monkeypatch):
    root = tmp_path/'browser'; root.mkdir()
    connection = {'endpoint': browser.ENDPOINT, 'purpose': 'career-agent-only', 'pid': 123,
                  'profile': str(root/'profile')}
    monkeypatch.setattr(browser.os, 'kill', lambda *args: None)
    monkeypatch.setattr(browser, '_process_args', lambda pid: f'Chrome --user-data-dir={root}/profile --remote-debugging-port=9223')
    path = root/'connection.json'; path.write_text(json.dumps(connection))
    assert browser._connection(root)['endpoint'] == browser.ENDPOINT
    for key, value in [('endpoint', 'http://example.com:9223'), ('profile', '/Users/person/Default'), ('purpose', 'other')]:
        path.write_text(json.dumps({**connection, key: value}))
        with pytest.raises(browser.BrowserStop): browser._connection(root)
    path.write_text(json.dumps(connection))
    monkeypatch.setattr(browser, '_process_args', lambda pid: f'Chrome --user-data-dir={root}/profile-other --remote-debugging-port=9223')
    with pytest.raises(browser.BrowserStop): browser._connection(root)


def test_missing_description_is_unreadable_not_filled_from_recommendations(fake_browser, monkeypatch):
    store, calls, _ = fake_browser
    rows, _ = browser.search_leads('PM', {}, store, 'one', 'run')
    monkeypatch.setattr(browser, '_navigate', lambda *args: {**posting_snapshot(), 'description': ''})
    pages = browser.read_postings(rows, store, 'one', 'run')
    assert pages[0]['read_status'] == 'unreadable'


def test_unknown_navigation_failure_pauses_and_keeps_action_count(fake_browser, monkeypatch):
    store, calls, _ = fake_browser
    def fail(*args): raise TimeoutError('Navigation unknown')
    monkeypatch.setattr(browser, '_navigate', fail)
    with pytest.raises(browser.BrowserStop): browser.search_leads('PM', {}, store, 'one', 'run')
    status = browser.browser_status(store)
    assert status['blocked'] and status['searches_used'] == 1


def test_corrupt_action_ledger_fails_closed_without_resetting_allowance(fake_browser):
    store, calls, _ = fake_browser
    root = browser._root(store); root.mkdir(parents=True)
    (root/'actions.json').write_text('{"version": 1, "searches": "zero"}')
    assert browser.browser_status(store)['configured'] is False
    with pytest.raises(browser.BrowserStop): browser.search_leads('PM', {}, store, 'one', 'run')
    assert calls == []


@pytest.mark.parametrize('description', ['', 'Responsibilities include project planning and vendor coordination. ' * 5])
def test_selected_top_card_closure_rejects_posting_even_with_valid_description(fake_browser, monkeypatch, description):
    store, _, _ = fake_browser
    rows, _ = browser.search_leads('PM', {}, store, 'one', 'run')
    snapshot = {**posting_snapshot(), 'description': description,
                'posting_text': description, 'closure_text': 'No longer accepting applications'}
    monkeypatch.setattr(browser, '_navigate', lambda *args: snapshot)
    pages = browser.read_postings(rows, store, 'one', 'run')
    assert pages[0]['read_status'] == 'closed'


def test_navigation_uses_atomic_posting_snapshot_and_separate_search_wait(monkeypatch):
    class FakePage:
        url = card()['url']
        def goto(self, *args, **kwargs): return None
        def evaluate(self, expression): return posting_snapshot()
    page = FakePage()
    waits = []
    atomic = {'atomic': True}
    monkeypatch.setattr(browser, '_wait_posting_snapshot', lambda page: waits.append('posting') or atomic)
    assert browser._navigate(page, card()['url']) is atomic
    monkeypatch.setattr(browser, '_wait_search_stable', lambda page: waits.append('search') or {'status': 'stable'})
    browser._navigate(page, browser.search_url('PM', {}))
    assert waits == ['posting', 'search']
    assert 'observedIds' in browser.SEARCH_READY_JS
    assert '[role="heading"]' in browser.SNAPSHOT_JS


def test_search_waits_for_hydrating_batch_instead_of_first_card(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(browser.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(browser.time, 'sleep', lambda duration: clock.__setitem__(0, clock[0] + duration))
    class Page:
        calls = 0
        def evaluate(self, script):
            self.calls += 1
            assert script == browser.SEARCH_READY_JS
            return {'ids': ['11111'] if clock[0] < 1.5 else ['11111', '22222', '33333']}
    page = Page()
    assert browser._wait_search_stable(page) == {'status': 'stable', 'observed_card_count': 3}
    assert 2.75 <= clock[0] < 12 and page.calls > 2


@pytest.mark.parametrize('state,status', [({'ids': []}, 'timeout'), ({'ids': [], 'stop': True}, 'terminal'), ({'ids': [], 'empty': True}, 'empty')])
def test_search_readiness_is_bounded_and_handles_terminal_or_empty(monkeypatch, state, status):
    clock = [0.0]
    monkeypatch.setattr(browser.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(browser.time, 'sleep', lambda duration: clock.__setitem__(0, clock[0] + duration))
    class Page:
        def evaluate(self, script): return state
    assert browser._wait_search_stable(Page())['status'] == status
    assert clock[0] <= 12


def test_search_diagnostic_and_incomplete_warning_are_traced(fake_browser, monkeypatch):
    store, calls, _ = fake_browser
    diagnostic = {'container': {'selector': 'fixture result list'}, 'posting_link_count': 2,
                  'samples': [{'href': card()['url']}], 'readiness': {'status': 'timeout', 'observed_card_count': 1}}
    monkeypatch.setattr(browser, '_navigate', lambda *a: {**search_snapshot(), 'search_diagnostics': diagnostic})
    rows, failures = browser.search_leads('PM', {}, store, 'one', 'run')
    assert len(rows) == 1 and 'may be incomplete' in failures[0]['reason']
    event = next(e for e in store.events('one', 'run') if e['kind'] == 'browser_search_diagnostic')
    assert event['payload'] == diagnostic


def test_search_snapshot_diagnostic_is_bounded_and_scoped_to_result_links():
    node = shutil.which('node')
    if not node: pytest.skip('Node runtime unavailable')
    script = r'''
function link(i, excluded=false) {
 const card = {innerText: 'Project Manager '+i, tagName:'LI', className:'job-card', getAttribute: name => name === 'data-job-id' ? String(100000+i) : null, querySelector: () => null};
 return {href:'https://www.linkedin.com/jobs/view/'+(100000+i)+'/?trackingId=observed', innerText:card.innerText,
 getAttribute:()=>null, querySelector:()=>null,
 closest: selector => selector.startsWith('.jobs-details') ? (excluded ? card : null) : card};
}
const links = Array.from({length:30},(_,i)=>link(i));
links.push(link(99,true));
const buttons = [4481378367,4479798880].map(id => ({innerText:'Forward Deployed Specialist (Verified job)\nForward Deployed Specialist \n\nElios AI\n\nChicago, IL (Remote)',
 getAttribute:name=>name==='componentkey'?'job-card-component-ref-'+id:name==='role'?'button':null,closest:()=>null}));
const results = {innerText:'Results',tagName:'UL',getAttribute:()=> 'list',querySelectorAll:selector=>selector.startsWith('div')?buttons:links};
const main = {innerText:'',querySelector:selector=>selector === '.jobs-search-results-list' ? results : selector === '[data-job-id], [data-entity-urn*="jobPosting:"]' ? {getAttribute:()=> '100000'} : null,querySelectorAll:()=>[]};
globalThis.document={querySelector:selector=>selector.startsWith('[aria-label="Primary content"') ? main : null,querySelectorAll:()=>[]};
globalThis.location={href:'https://www.linkedin.com/jobs/search/?keywords=PM'};
const snapshot = ''' + browser.SNAPSHOT_JS + r''';
process.stdout.write(JSON.stringify(snapshot()));
'''
    result = subprocess.run([node, '-e', script], text=True, capture_output=True, check=True)
    snapshot = json.loads(result.stdout)
    assert snapshot['selected_job_id'] is None  # A result card is not a selected detail panel.
    diagnostic = snapshot['search_diagnostics']
    assert diagnostic['container']['selector'] == '.jobs-search-results-list'
    assert diagnostic['job_link_count'] == diagnostic['posting_link_count'] == 30
    assert len(diagnostic['samples']) == 20 and len(diagnostic['observed_posting_ids']) == 32
    assert diagnostic['component_card_count'] == 2
    assert len(snapshot['cards']) == 32
    assert snapshot['cards'][0]['company'] == 'Elios AI' and snapshot['cards'][0]['location'] == 'Chicago, IL (Remote)'
    assert diagnostic['samples'][0]['href'] == 'https://www.linkedin.com/jobs/view/100000/?trackingId=observed'
    assert '100099' not in diagnostic['observed_posting_ids']


@pytest.mark.parametrize('has_description,company_label,terminal,expected', [
    (False, '', '', False),
    (False, 'Eliza', '', False),
    (True, '', '', False),
    (True, 'Eliza', '', True),
    (False, '', 'No longer accepting applications', True),
    (False, '', 'login', True),
])
def test_posting_readiness_waits_for_description_and_named_employer(has_description, company_label, terminal, expected):
    snapshot = {'url': 'https://www.linkedin.com/login' if terminal == 'login' else card()['url'],
                'title': 'Project Manager',
                'surface_text': '\n'.join([terminal, 'About the job', posting_snapshot()['description'] if has_description else '', 'Set alert for similar jobs']),
                'company_links': [{'url': 'https://www.linkedin.com/company/elizahq/life/', 'name': company_label}]}
    _, _, reason, ready = browser._posting_snapshot_state(snapshot)
    assert bool(reason or ready) is expected


def semantic_snapshot():
    return {'url': card()['url'], 'title': card()['title'],
            'company_links': [{'name': 'Company, Eliza.', 'url': 'https://www.linkedin.com/company/elizahq/life/'}],
            'surface_text': '\n'.join(['Eliza', card()['title'],
                'United States · 2 weeks ago · 100 applicants', 'Remote', 'Full-time', 'About the job',
                posting_snapshot()['description'], 'Set alert for similar jobs',
                'Senior Manager at Other Company', 'No longer accepting applications'])}


def test_atomic_posting_wait_preserves_the_stable_observation_without_a_second_snapshot(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(browser.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(browser.time, 'sleep', lambda duration: clock.__setitem__(0, clock[0] + duration))
    class Page:
        calls = 0
        last = None
        def evaluate(self, script):
            assert script == browser.SNAPSHOT_JS
            self.calls += 1
            self.last = semantic_snapshot()
            # A named employer can appear transiently before the page settles.
            if clock[0] < 1 and clock[0] != 0.5: self.last['company_links'] = []
            return self.last
    page = Page()
    result = browser._wait_posting_snapshot(page)
    assert result is page.last
    assert result['posting_diagnostics']['status'] == 'stable'
    assert result['posting_diagnostics']['company'] == 'Eliza'
    assert result['posting_diagnostics']['company_url'] == 'https://www.linkedin.com/company/elizahq/life/'
    assert 2 <= clock[0] < 12
    metadata, _ = browser.enrich_posting_snapshot(result, {**card(), 'company': 'Unknown'})
    assert metadata['company'] == result['posting_diagnostics']['company']


def test_atomic_posting_timeout_explains_missing_employer_without_retry(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(browser.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(browser.time, 'sleep', lambda duration: clock.__setitem__(0, clock[0] + duration))
    class Page:
        def evaluate(self, script): return {**semantic_snapshot(), 'company_links': []}
    result = browser._wait_posting_snapshot(Page())
    assert clock[0] == 12
    assert result['posting_diagnostics']['status'] == 'timeout'
    assert result['posting_diagnostics']['company'] is None
    assert result['posting_diagnostics']['description_chars'] > 100


def test_semantic_layout_extracts_selected_job_metadata_without_recommendations():
    metadata, snapshot = browser.enrich_posting_snapshot(semantic_snapshot(), {**card(), 'company': 'Unknown'})
    assert metadata['company'] == 'Eliza'
    assert metadata['company_url'] == 'https://www.linkedin.com/company/elizahq/life/'
    assert metadata['location'] == 'United States'
    assert metadata['remote_status'] == 'remote' and metadata['employment_type'] == 'full_time'
    assert snapshot['description'] == posting_snapshot()['description']
    assert snapshot['closure_text'] == '' and 'Other Company' not in snapshot['posting_text']


def test_semantic_header_closure_is_preserved():
    snapshot = semantic_snapshot()
    snapshot['surface_text'] = snapshot['surface_text'].replace('About the job', 'No longer accepting applications\nAbout the job')
    _, result = browser.enrich_posting_snapshot(snapshot, card())
    assert result['closure_text'] == 'No longer accepting applications'


@pytest.mark.parametrize('name_field', ['labelledby', 'image_alt', 'title'])
def test_company_link_accessible_name_fallback(name_field):
    snapshot = semantic_snapshot()
    snapshot['company_links'][0].pop('name')
    snapshot['company_links'][0][name_field] = 'Company, Eliza.'
    metadata, _ = browser.enrich_posting_snapshot(snapshot, card())
    assert metadata['company'] == 'Eliza'
    assert metadata['company_url'] == 'https://www.linkedin.com/company/elizahq/life/'


def test_updated_extractor_refreshes_only_old_unreadable_pages_with_existing_allowance(fake_browser, monkeypatch):
    store, calls, _ = fake_browser
    rows, _ = browser.search_leads('PM', {}, store, 'one', 'run')
    root = browser._root(store); state = browser._read_state(root)
    state['searches'] = 3
    state['posting_reads'] = 3
    state['page_cache'][rows[0]['id']] = {**rows[0], 'read_status': 'unreadable'}
    browser._save_state(root, state)
    assert browser.cached_leads(store)[0]['needs_refresh']
    monkeypatch.setattr(browser, '_navigate', lambda *args: semantic_snapshot())
    pages = browser.read_postings(rows, store, 'one', 'resume')
    assert pages[0]['read_status'] == 'page_checked' and pages[0]['company'] == 'Eliza'
    assert pages[0]['extractor_version'] == browser.EXTRACTOR_VERSION
    assert browser.browser_status(store)['posting_reads_used'] == 4
    assert browser.browser_status(store)['searches_used'] == 3
    assert any(e['kind'] == 'browser_cache_refresh' for e in store.events('one', 'resume'))
    browser.read_postings(rows, store, 'one', 'next')
    assert browser.browser_status(store)['posting_reads_used'] == 4
    assert not browser.cached_leads(store)[0]['needs_refresh']


@pytest.mark.parametrize('new_read', ['readable', 'unreadable', 'closed'])
def test_source_isolation_refresh_never_falls_back_to_old_readable_evidence(fake_browser, monkeypatch, new_read):
    store, _, _ = fake_browser
    rows, _ = browser.search_leads('PM', {}, store, 'one', 'run')
    old = browser.read_postings(rows, store, 'one', 'run')[0]
    root = browser._root(store); state = browser._read_state(root)
    state['searches'], state['posting_reads'] = 3, 6
    state['page_cache'][rows[0]['id']] = {**old, 'company': 'Example', 'company_url': 'https://www.linkedin.com/company/example/', 'extractor_version': 7}
    browser._save_state(root, state)
    assert browser.cached_leads(store)[0]['needs_refresh']
    snapshot = semantic_snapshot() if new_read == 'readable' else {'url': rows[0]['url']}
    if new_read == 'closed': snapshot['closure_text'] = 'No longer accepting applications'
    monkeypatch.setattr(browser, '_navigate', lambda *args: snapshot)
    page = browser.read_postings(rows, store, 'one', 'resume')[0]
    assert browser.browser_status(store)['posting_reads_used'] == 7
    assert browser.browser_status(store)['searches_used'] == 3
    if new_read == 'readable':
        assert page['company'] == 'Eliza' and page['company_url']
    elif new_read == 'unreadable':
        assert page['content'] != old['content'] and page['observed_at'] != old['observed_at']
        assert page['read_status'] == 'unreadable'
    else:
        assert page['read_status'] == 'closed'
    assert not browser.cached_leads(store)[0]['needs_refresh']
    browser.read_postings(rows, store, 'one', 'next')
    assert browser.browser_status(store)['posting_reads_used'] == 7
    assert any('Source-isolation' in e['payload'].get('reason', '') for e in store.events('one', 'resume'))


def test_batch_retains_cached_and_completed_pages_when_navigation_allowance_ends(fake_browser):
    store, _, _ = fake_browser
    rows, _ = browser.search_leads('PM', {}, store, 'one', 'run')
    cached = browser.read_postings(rows, store, 'one', 'run')[0]
    second = {**rows[0], 'id': 'second', 'url': card('4481415274')['url']}
    third = {**rows[0], 'id': 'third', 'url': card('4481415275')['url']}
    root = browser._root(store); state = browser._read_state(root)
    state['observed'].update(second=second, third=third)
    state['posting_reads'] = browser.MAX_POSTING_READS - 1
    browser._save_state(root, state)
    # Fake navigation must return the actual requested posting URL.
    # The fake browser fixture is otherwise a complete isolated local worker.
    from unittest.mock import patch
    with patch.object(browser, '_navigate', side_effect=lambda page, url: {**posting_snapshot(), 'url': url}):
        pages = browser.read_postings([rows[0], second, third], store, 'one', 'final')
    assert [p['read_status'] for p in pages] == ['page_checked', 'page_checked', 'budget_skipped']
    assert pages[0] == cached
    assert browser.browser_status(store)['posting_reads_used'] == browser.MAX_POSTING_READS
    assert 'third' not in browser._read_state(root)['page_cache']


def test_old_readable_cache_is_not_usable_when_source_refresh_allowance_ends(fake_browser):
    store, _, _ = fake_browser
    rows, _ = browser.search_leads('PM', {}, store, 'one', 'run')
    cached = browser.read_postings(rows, store, 'one', 'run')[0]
    root = browser._root(store); state = browser._read_state(root)
    state['page_cache'][rows[0]['id']] = {**cached, 'extractor_version': browser.MIN_TRUSTED_EXTRACTOR_VERSION-1}
    state['posting_reads'] = browser.MAX_POSTING_READS
    browser._save_state(root, state)
    result = browser.read_postings(rows, store, 'one', 'final')[0]
    assert result['read_status'] == 'budget_skipped' and result['content'] != cached['content']
    assert browser.browser_status(store)['cached_readable_count'] == 0
    assert browser.cached_leads(store)[0]['cached_read_status'] == 'stale'
    assert browser.cached_leads(store)[0]['needs_refresh']


def test_capture_reparses_only_latest_loaded_search_without_navigation_or_counters(fake_browser, monkeypatch):
    store, calls, _ = fake_browser
    requested = browser.search_url('AI', {})
    observed = 'https://www.linkedin.com/jobs/search-results/?keywords=AI'
    store.event('one', 'latest', 'browser_response', {'operation': 'search', 'url': requested, 'observed_url': observed})
    snapshots = []
    class Page:
        url = observed
        def evaluate(self, expression):
            snapshots.append(expression)
            return {**search_snapshot(), 'url': observed}
    @contextmanager
    def connection(conn, **kwargs):
        assert kwargs == {'require_existing': True}
        yield Page()
    monkeypatch.setattr(browser, '_browser_page', connection)
    monkeypatch.setattr(browser, '_wait_search_stable', lambda page: {'status': 'stable', 'observed_card_count': 1})
    root = browser._root(store); root.mkdir(parents=True, exist_ok=True)
    state = browser._read_state(root); state['searches'] = browser.MAX_SEARCHES; state['posting_reads'] = browser.MAX_POSTING_READS-1
    browser._save_state(root, state)
    rows = browser.capture_current_search(store, 'one', 'latest')
    assert len(rows) == 1 and rows[0]['native_filter_application'] == 'unconfirmed'
    assert browser.capture_current_search(store, 'one', 'latest') == rows
    assert len(snapshots) == 1 and calls == []
    state = browser._read_state(root)
    assert state['searches'] == browser.MAX_SEARCHES and state['posting_reads'] == browser.MAX_POSTING_READS-1
    assert rows[0]['id'] in state['observed']
    with pytest.raises(browser.BrowserStop, match='latest observed search'):
        browser.capture_current_search(store, 'one', 'older')


def test_capture_refuses_changed_tab_before_any_dom_read(fake_browser, monkeypatch):
    store, calls, _ = fake_browser
    store.event('one', 'latest', 'browser_response', {'operation': 'search', 'url': browser.search_url('AI', {}), 'observed_url': browser.search_url('AI', {})})
    class Page:
        url = card()['url']
        def evaluate(self, expression): pytest.fail('No read of a different surface')
    @contextmanager
    def connection(conn, **kwargs): yield Page()
    monkeypatch.setattr(browser, '_browser_page', connection)
    with pytest.raises(browser.BrowserStop, match='Current tab differs'):
        browser.capture_current_search(store, 'one', 'latest')
    assert calls == []


def test_posting_timeout_observes_without_retry_and_keeps_next_job_available(fake_browser, monkeypatch):
    store, calls, _ = fake_browser
    class Page:
        def evaluate(self, script): return search_snapshot()
    @contextmanager
    def session(connection): yield Page()
    monkeypatch.setattr(browser, '_browser_page', session)
    leads, _ = browser.search_leads('project manager', {}, store, 'c', 'r')
    def timeout(page, url): raise TimeoutError('click did not complete')
    monkeypatch.setattr(browser, '_navigate', timeout)
    pages = browser.read_postings(leads, store, 'c', 'r')
    assert pages[0]['read_status'] == 'unreadable'
    assert browser.browser_status(store)['blocked'] is None
    assert browser.browser_status(store)['posting_reads_used'] == 1


def test_timeout_observation_still_stops_on_challenge(fake_browser, monkeypatch):
    store, _, _ = fake_browser
    leads, _ = browser.search_leads('project manager', {}, store, 'c', 'r')
    class Page:
        def evaluate(self, script): return {'url':'https://www.linkedin.com/checkpoint/challenge/', 'challenge_visible':True}
    @contextmanager
    def session(connection): yield Page()
    monkeypatch.setattr(browser, '_browser_page', session)
    monkeypatch.setattr(browser, '_navigate', lambda *a: (_ for _ in ()).throw(TimeoutError()))
    with pytest.raises(browser.BrowserStop): browser.read_postings(leads, store, 'c', 'r')
    assert browser.browser_status(store)['blocked']


def test_search_timeout_does_not_attribute_old_cards_to_new_query(fake_browser, monkeypatch):
    store, _, _ = fake_browser
    class Page:
        def evaluate(self, script): return search_snapshot()
    @contextmanager
    def session(connection): yield Page()
    monkeypatch.setattr(browser, '_browser_page', session)
    monkeypatch.setattr(browser, '_navigate', lambda *a: (_ for _ in ()).throw(TimeoutError()))
    with pytest.raises(browser.BrowserTransient): browser.search_leads('different role', {}, store, 'c', 'r')
    assert not browser._read_state(browser._root(store))['observed']
    assert browser.browser_status(store)['blocked'] is None


@pytest.mark.parametrize('headless',[True,False])
def test_only_headless_tab_is_activated(monkeypatch,headless):
    from types import SimpleNamespace as NS
    calls=[]
    page=NS(url='https://www.linkedin.com/jobs/search/',bring_to_front=lambda:calls.append('activate'))
    context=NS(pages=[page])
    client=NS(contexts=[context])
    @contextmanager
    def playwright():yield NS(chromium=NS(connect_over_cdp=lambda *a,**k:client))
    monkeypatch.setattr('playwright.sync_api.sync_playwright',playwright)
    monkeypatch.setattr(browser,'_process_args',lambda pid:'chrome --headless=new' if headless else 'chrome --new-window')
    with browser._browser_page({'endpoint':'local','pid':1}) as result:assert result is page
    assert calls==(['activate'] if headless else [])


def test_three_consecutive_timeouts_stop_without_extra_navigation(fake_browser, monkeypatch):
    store, _, _ = fake_browser
    leads, _ = browser.search_leads('project manager', {}, store, 'c', 'r')
    class Page:
        def evaluate(self, script): return search_snapshot()
    @contextmanager
    def session(connection): yield Page()
    monkeypatch.setattr(browser, '_browser_page', session)
    monkeypatch.setattr(browser, '_navigate', lambda *a: (_ for _ in ()).throw(TimeoutError()))
    for _ in range(2):assert browser.read_postings(leads, store, 'c', 'r')[0]['read_status']=='unreadable'
    with pytest.raises(browser.BrowserStop,match='Three consecutive'):
        browser.read_postings(leads, store, 'c', 'r')
    assert browser.browser_status(store)['posting_reads_used']==3

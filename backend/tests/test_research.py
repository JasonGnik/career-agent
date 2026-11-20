"""Specialist execution/evidence regressions. No external requests or credentials."""
import json
import pytest
from career_agent.providers import ModelReply, BudgetStop
from career_agent.store import Store
from career_agent.research import execute_research, validate_report
from career_agent.research_models import ResearchSubmission
from career_agent.research_sources import source_id, checked_source, search_sources, read_sources
from career_agent import research_sources

JOB = {'id': 'job:1', 'title': 'Implementation Project Manager', 'company': 'Acme Systems',
       'url': 'https://acme.example/jobs/1', 'location': 'Chicago', 'description': 'Coordinate implementation projects.'}
URL = 'https://acme.example/about'
TEXT = 'Acme Systems develops workflow software for logistics teams. Our company delivers implementation services and customer training for organizations using our products.'
PERSON_URL = 'https://www.linkedin.com/in/jane-example'
PERSON_TEXT = 'Jane Example is Talent Acquisition Partner at Acme Systems. Jane leads recruiting for the implementation team. This public professional profile describes her employer affiliation and work responsibilities.'


def row(url=URL, content=TEXT):
    return {'id': source_id(url), 'url': url, 'title': 'Acme Systems', 'content': content}


def finding(quote='Acme Systems develops workflow software for logistics teams.'):
    return {'category': 'product', 'claim': 'Acme Systems builds logistics workflow software.',
            'citations': [{'source_id': source_id(URL), 'quote': quote}]}


def contact(**updates):
    return {'name': 'Jane Example', 'role': 'Talent Acquisition Partner', 'company': 'Acme Systems',
            'profile_url': PERSON_URL, 'relationship': 'employer_recruiter',
            'citations': [{'source_id': source_id(PERSON_URL), 'quote': 'Jane Example is Talent Acquisition Partner at Acme Systems. Jane leads recruiting for the implementation team.'}], **updates}


class Model:
    name = 'offline-research'
    def __init__(self, actions):
        self.actions = iter(actions)
        self.calls = 0
        self.contexts = []
    def generate(self, messages, tools, system, **kwargs):
        self.calls += 1
        self.contexts.append(json.dumps(messages))
        assert kwargs['stage'] in ('company_research', 'recruiter_research')
        assert 'PRIVATE RESUME' not in self.contexts[-1]
        action = next(self.actions)
        if isinstance(action, Exception): raise action
        tool, args = action
        return ModelReply([{'type': 'tool_use', 'id': str(self.calls), 'name': tool, 'input': args}], call_id=f'model-{self.calls}')


def run_research(tmp_path, agent, actions, rows=None, reader=None):
    store = Store(tmp_path)
    store.put('one', 'document', 'resume', {'text': 'PRIVATE RESUME'})
    ids = store.enqueue_research('one', JOB, [agent])
    model = Model(actions)
    execute_research(store, store.claim(), model,
        source_loader=lambda *a: rows if rows is not None else [row()],
        page_reader=reader or (lambda rows: [checked_source(r, r['content']) for r in rows]))
    result = next(r for r in store.runs('one') if r['id'] == ids[agent])
    return store, result, model


def test_company_batch_search_read_report_with_citations_and_agent_episode(tmp_path):
    store, run, model = run_research(tmp_path, 'company', [
        ('search_sources', {'query': 'Acme Systems company products'}),
        ('read_sources', {'source_ids': [source_id(URL)]}),
        ('submit_research', {'findings': [finding()], 'unknowns': ['Team size not published.']}),
    ])
    assert run['status'] == 'completed' and model.calls == 3
    assert run['report']['findings'][0]['citations'][0]['url'] == URL
    assert run['report']['contacts'] == []
    assert store.episodes('one', 'company')[0]['details']['job_id'] == JOB['id']
    assert store.episodes('one', 'opportunity') == []
    assert run['evaluation']['relevance'] == 'needs_human_review'
    assert {e['kind'] for e in store.events('one', run['id'])} >= {'run_started', 'tool_started', 'tool_result', 'research_report', 'evaluation', 'run_finished'}


def test_recruiter_profile_requires_read_identity_and_role_evidence(tmp_path):
    _, run, _ = run_research(tmp_path, 'recruiter', [
        ('search_sources', {'query': 'Acme Systems talent acquisition'}),
        ('read_sources', {'source_ids': [source_id(PERSON_URL)]}),
        ('submit_research', {'contacts': [contact()]}),
    ], rows=[row(PERSON_URL, PERSON_TEXT)])
    assert run['status'] == 'completed'
    person = run['report']['contacts'][0]
    assert person['role_assignment'] == 'not_confirmed'
    assert person['verification'] == 'public_affiliation_evidence'
    assert 'email' not in person and 'phone' not in person
    assert run['report']['unknowns']


def test_no_supported_recruiter_is_an_honest_completed_outcome(tmp_path):
    _, run, _ = run_research(tmp_path, 'recruiter', [
        ('search_sources', {'query': 'Acme Systems recruiters'}),
        ('submit_research', {'contacts': [], 'unknowns': ['No public contact evidence found.']}),
    ], rows=[])
    assert run['status'] == 'completed' and run['report']['status'] == 'no_supported_contacts'
    assert run['report']['contacts'] == []


@pytest.mark.parametrize('alter', [
    lambda p: p.update(profile_url='https://invented.example/profile'),
    lambda p: p.update(name='Someone Invented'),
    lambda p: p.update(role='Senior Recruiting Director'),
    lambda p: p.update(company='Different Employer'),
])
def test_contact_identity_cannot_be_fabricated(alter):
    person = contact()
    alter(person)
    pages = {source_id(PERSON_URL): checked_source(row(PERSON_URL, PERSON_TEXT), PERSON_TEXT)}
    with pytest.raises(ValueError):
        validate_report(ResearchSubmission(contacts=[person]), 'recruiter', JOB, pages)


def test_guessed_email_and_unread_search_snippet_rejected():
    with pytest.raises(ValueError): ResearchSubmission(contacts=[contact(email='jane@acme.example')])
    with pytest.raises(ValueError, match='read successfully'):
        validate_report(ResearchSubmission(contacts=[contact()]), 'recruiter', JOB, {source_id(PERSON_URL): row(PERSON_URL, PERSON_TEXT)})


def test_fabricated_quote_and_employer_namesake_rejected():
    pages = {source_id(URL): checked_source(row(), TEXT)}
    with pytest.raises(ValueError, match='exactly'):
        validate_report(ResearchSubmission(findings=[finding('Acme Systems raised $1 billion.')]), 'company', JOB, pages)
    with pytest.raises(ValueError, match='selected employer'):
        validate_report(ResearchSubmission(findings=[finding()]), 'company', {**JOB, 'company': 'Other Company'}, pages)


def test_historical_affiliation_is_not_a_current_contact():
    text = PERSON_TEXT.replace('is Talent', 'was formerly Talent')
    person = contact(citations=[{'source_id': source_id(PERSON_URL), 'quote': text}])
    # "formerly" should be treated the same as "former".
    with pytest.raises(ValueError, match='Historical'):
        validate_report(ResearchSubmission(contacts=[person]), 'recruiter', JOB, {source_id(PERSON_URL): checked_source(row(PERSON_URL, text), text)})


def test_company_cannot_submit_contacts():
    with pytest.raises(ValueError, match='Company research'):
        validate_report(ResearchSubmission(contacts=[contact()]), 'company', JOB, {})


def test_budget_stop_terminates_research_without_discarding_trace(tmp_path):
    store, run, model = run_research(tmp_path, 'company', [BudgetStop('Budget exhausted')])
    assert model.calls == 1 and run['status'] == 'partial'
    assert run['stop_reason'] == 'budget_or_accounting_limit'
    assert run['report']['status'] == 'incomplete'
    assert store.events('one', run['id'])[-1]['kind'] == 'run_finished'


def test_scoped_memory_does_not_pull_other_agents_or_biography(tmp_path):
    from career_agent.research import retrieve
    store = Store(tmp_path)
    store.put('one', 'agent_fact', 'company', {'agent': 'company', 'text': 'Acme Systems product evidence'})
    store.put('one', 'agent_fact', 'recruiter', {'agent': 'recruiter', 'text': 'Acme Systems recruiter evidence'})
    store.put('one', 'fact', 'bio', {'text': 'Acme Systems PRIVATE RESUME'})
    result = retrieve(store, 'one', 'company', 'Acme Systems')
    assert [r['id'] for r in result['facts']] == ['company']
    assert 'PRIVATE' not in json.dumps(result)


def test_company_dependency_is_background_not_automatically_verified(tmp_path):
    store = Store(tmp_path)
    ids = store.enqueue_research('one', JOB, ['company', 'recruiter'])
    company = store.claim()
    prior = {'findings': [finding()], 'sources': [row()]}
    store.finish('one', company['id'], 'completed', {'report': prior})
    recruiter = store.claim()
    model = Model([('read_sources', {'source_ids': [source_id(URL)]}), ('submit_research', {'contacts': []})])
    calls = []
    def reader(rows): calls.append(rows); return [checked_source(r, TEXT) for r in rows]
    execute_research(store, recruiter, model, page_reader=reader)
    assert calls and 'prior_company_findings_untrusted' in model.contexts[0]
    result = next(r for r in store.runs('one') if r['id'] == ids['recruiter'])
    assert result['report']['contacts'] == []


def configure_sources(monkeypatch):
    monkeypatch.setattr(research_sources, 'settings', lambda: {'TAVILY_API_KEY': 'test'})
    monkeypatch.setattr(research_sources, 'readiness', lambda *a: {'ready': True, 'run_cap': 1, 'total_cap': 2})


def test_general_source_search_keeps_professional_profiles_and_shares_cache(tmp_path, monkeypatch):
    configure_sources(monkeypatch)
    store = Store(tmp_path)
    calls = []
    def search(query, domains, **kwargs):
        calls.append((query, domains))
        return {'results': [{'url': PERSON_URL, 'title': 'Jane Example', 'content': PERSON_TEXT}], 'usage': {'credits': 1}}
    monkeypatch.setattr(research_sources.tavily_search, 'search', search)
    first = search_sources(object(), 'Acme Systems recruiter', store, 'one', 'company-run')
    second = search_sources(object(), 'acme  systems recruiter', store, 'one', 'recruiter-run')
    assert first == second and len(calls) == 1 and calls[0][1] == []
    assert first[0]['url'] == PERSON_URL
    assert store.run_cost('one', 'company-run')['estimated_usd'] == .008
    assert store.run_cost('one', 'recruiter-run')['estimated_usd'] == 0


def test_shared_page_cache_avoids_repeated_paid_extraction(tmp_path, monkeypatch):
    configure_sources(monkeypatch)
    store = Store(tmp_path)
    calls = []
    def extract(urls, **kwargs):
        calls.append(urls)
        return {'results': [{'url': URL, 'raw_content': TEXT}], 'usage': {'credits': 1}}
    monkeypatch.setattr(research_sources.tavily_search, 'extract', extract)
    first = read_sources(object(), [row()], store, 'one', 'company-run')
    second = read_sources(object(), [row()], store, 'one', 'recruiter-run')
    assert len(calls) == 1 and first[0]['content'] == second[0]['content']
    assert store.run_cost('one', 'recruiter-run')['estimated_usd'] == 0


def test_failed_source_read_preserves_reservation_and_has_no_retry(tmp_path, monkeypatch):
    configure_sources(monkeypatch)
    store = Store(tmp_path)
    def fail(*a, **k): raise RuntimeError('Test failure')
    monkeypatch.setattr(research_sources.tavily_search, 'extract', fail)
    with pytest.raises(RuntimeError, match='reservation retained'):
        read_sources(object(), [row()], store, 'one', 'run')
    assert store.run_cost('one', 'run')['reserved_usd'] == .008
    assert store.run_cost('one', 'run')['unsettled_calls'] == 1


@pytest.mark.parametrize('phrase', ['was Talent Acquisition Partner at', 'worked as Talent Acquisition Partner for', 'served as Talent Acquisition Partner with'])
def test_past_tense_affiliation_rejected(phrase):
    text = f'Jane Example {phrase} Acme Systems. She has recruiting experience.'
    person = contact(citations=[{'source_id': source_id(PERSON_URL), 'quote': text}])
    page = {**row(PERSON_URL, text), 'read_status': 'page_checked'}
    with pytest.raises(ValueError, match='Historical'):
        validate_report(ResearchSubmission(contacts=[person]), 'recruiter', JOB, {source_id(PERSON_URL): page})


def test_agency_cannot_be_mislabeled_employer_recruiter():
    text = 'Jane Example is Talent Acquisition Partner at Example Staffing, recruiting for Acme Systems.'
    person = contact(company='Example Staffing', citations=[{'source_id': source_id(PERSON_URL), 'quote': text}])
    page = {**row(PERSON_URL, text), 'read_status': 'page_checked'}
    with pytest.raises(ValueError, match='not an agency'):
        validate_report(ResearchSubmission(contacts=[person]), 'recruiter', JOB, {source_id(PERSON_URL): page})
    person['relationship'] = 'agency_for_role'
    report = validate_report(ResearchSubmission(contacts=[person]), 'recruiter', JOB, {source_id(PERSON_URL): page})
    assert len(report['contacts']) == 1


def test_agency_requires_connection_not_merely_two_company_names():
    text = 'Jane Example is Talent Acquisition Partner at Example Staffing. Acme Systems is a company with recruiting roles.'
    person = contact(company='Example Staffing', relationship='agency_for_role', citations=[{'source_id': source_id(PERSON_URL), 'quote': text}])
    page = {**row(PERSON_URL, text), 'read_status': 'page_checked'}
    with pytest.raises(ValueError, match='explicit agency'):
        validate_report(ResearchSubmission(contacts=[person]), 'recruiter', JOB, {source_id(PERSON_URL): page})


def test_malformed_search_urls_are_skipped(tmp_path, monkeypatch):
    configure_sources(monkeypatch)
    monkeypatch.setattr(research_sources.tavily_search, 'search', lambda *a, **k: {
        'results': [{'url': 123, 'content': TEXT}, {'url': ['bad'], 'content': TEXT},
                    {'url': URL, 'title': 'Acme', 'content': TEXT}], 'usage': {'credits': 1}})
    result = search_sources(object(), 'Acme company', Store(tmp_path), 'one', 'run')
    assert [r['url'] for r in result] == [URL]


def test_company_name_match_does_not_claim_identity_verified():
    job = {**JOB, 'company': 'Eliza', 'company_url': 'https://www.linkedin.com/company/elizahq/life/'}
    text = 'Eliza makes a healthcare chatbot for hospital patients. This is an unrelated namesake source.'
    url = 'https://namesake.example/about'
    page = {**row(url, text), 'read_status': 'page_checked'}
    parsed = ResearchSubmission(findings=[{'category': 'product', 'claim': 'Eliza makes a healthcare chatbot.',
        'citations': [{'source_id': source_id(url), 'quote': 'Eliza makes a healthcare chatbot for hospital patients.'}]}])
    report = validate_report(parsed, 'company', job, {page['id']: page})
    assert report['identity']['status'] == 'unresolved'
    assert any('namesakes' in u for u in report['unknowns'])


def test_observed_linkedin_company_sections_share_identity_but_namesakes_do_not():
    from career_agent.research import employer_identity
    job = {**JOB, 'company': 'Eliza', 'company_url': 'https://www.linkedin.com/company/elizahq/life/'}
    correct_url = 'https://www.linkedin.com/company/elizahq/about/'
    wrong_url = 'https://www.linkedin.com/company/eliza-health/'
    text = 'Eliza describes its business and professional team here.'
    wrong = {**row(wrong_url, text), 'read_status': 'page_checked'}
    correct = {**row(correct_url, text), 'read_status': 'page_checked'}
    assert employer_identity(job, {wrong['id']: wrong})['status'] == 'unresolved'
    identity = employer_identity(job, {correct['id']: correct, wrong['id']: wrong})
    assert identity['status'] == 'observed_employer_source_read'
    assert identity['source_ids'] == [correct['id']]


def test_observed_company_link_is_available_without_guessing_a_domain(tmp_path):
    store = Store(tmp_path)
    company_url = 'https://www.linkedin.com/company/acme-systems/life/'
    job = {**JOB, 'company_url': company_url}
    ids = store.enqueue_research('one', job, ['company'])
    model = Model([('read_sources', {'source_ids': [source_id(company_url)]}),
                   ('submit_research', {'findings': []})])
    execute_research(store, store.claim(), model,
        page_reader=lambda rows: [{**r, 'content': '', 'read_status': 'unreadable'} for r in rows])
    initial = json.loads(model.contexts[0])[0]['content']
    context = json.loads(initial)
    assert context['job']['company_url'] == company_url
    assert company_url in [r['url'] for r in context['observed_sources']]
    assert context['job']['description'] == JOB['description']
    result = next(r for r in store.runs('one') if r['id'] == ids['company'])
    assert result['evaluation']['identity_checks'] == 'unresolved'


@pytest.mark.parametrize('company', [None, '', '  ', 'Unknown', ' UNKNOWN '])
def test_harness_rejects_missing_employer_before_constructing_provider(tmp_path, monkeypatch, company):
    store = Store(tmp_path)
    ids = store.enqueue_research('one', {**JOB, 'company': company}, ['company'])
    monkeypatch.setattr('career_agent.research.AnthropicProvider', lambda *a: pytest.fail('No provider construction for unknown employer'))
    execute_research(store, store.claim())
    run = next(r for r in store.runs('one') if r['id'] == ids['company'])
    assert run['status'] == 'failed'
    assert run['stop_reason'] == 'execution_error'
    assert store.usage('one') == {'actual': 0, 'held': 0}
    assert not any(e['kind'] == 'model_turn' for e in store.events('one', run['id']))


def mixed_contacts():
    # The second item's name is deliberately absent from its cited profile.
    return [contact(), contact(name='Alex Missing')]


@pytest.mark.parametrize('ending', ['repair', 'budget', 'decision'])
def test_valid_contact_survives_bad_sibling_and_terminal_stop(tmp_path, ending):
    actions = [('search_sources', {'query': 'Acme Systems recruiter'}),
               ('read_sources', {'source_ids': [source_id(PERSON_URL)]})]
    if ending == 'decision':
        actions += [('load_skill', {}), ('retrieve_memory', {'query': 'Acme'}), ('retrieve_memory', {'query': 'Acme'})]
    actions += [('submit_research', {'contacts': mixed_contacts()})]
    if ending == 'repair': actions += [('submit_research', {'contacts': mixed_contacts()})]
    if ending == 'budget': actions += [BudgetStop('Shared budget exhausted')]
    store, run, model = run_research(tmp_path, 'recruiter', actions, rows=[row(PERSON_URL, PERSON_TEXT)])
    assert run['status'] == 'partial'
    assert run['stop_reason'] == {'repair': 'validation_partial', 'budget': 'budget_or_accounting_limit', 'decision': 'decision_limit'}[ending]
    assert [p['name'] for p in run['report']['contacts']] == ['Jane Example']
    assert run['report']['rejections'] and 'Alex Missing' in run['report']['rejections'][0]['message']
    assert 'name' in run['report']['rejections'][0]['message']
    assert run['evaluation']['item_validation'] == 'partial'
    assert model.calls == (6 if ending == 'decision' else 4)
    accepted_events = [e for e in store.events('one', run['id']) if e['kind'] == 'research_report']
    assert accepted_events[0]['payload']['contacts'][0]['name'] == 'Jane Example'


def test_one_compact_repair_can_add_valid_sibling_without_duplicate_contacts(tmp_path):
    second_url = 'https://www.linkedin.com/in/alex-example'
    text = PERSON_TEXT.replace('Jane Example', 'Alex Example')
    second = contact(name='Alex Example', profile_url=second_url,
        citations=[{'source_id': source_id(second_url), 'quote': text[:text.index(' This public')]}])
    invalid = {**second, 'role': 'Talent Acquisition Partner (recruiting contact)'}
    _, run, model = run_research(tmp_path, 'recruiter', [
        ('search_sources', {'query': 'Acme Systems recruiter'}),
        ('read_sources', {'source_ids': [source_id(PERSON_URL), source_id(second_url)]}),
        ('submit_research', {'contacts': [contact(), invalid]}),
        ('submit_research', {'contacts': [contact(), second]}),
    ], rows=[row(PERSON_URL, PERSON_TEXT), row(second_url, text)])
    assert model.calls == 4 and run['status'] == 'completed'
    assert [p['name'] for p in run['report']['contacts']] == ['Jane Example', 'Alex Example']
    assert run['report']['rejections'] == []


def test_repair_cannot_trigger_more_network_work(tmp_path):
    store, run, model = run_research(tmp_path, 'recruiter', [
        ('search_sources', {'query': 'Acme Systems recruiter'}),
        ('read_sources', {'source_ids': [source_id(PERSON_URL)]}),
        ('submit_research', {'contacts': mixed_contacts()}),
        ('search_sources', {'query': 'another search would cost money'}),
    ], rows=[row(PERSON_URL, PERSON_TEXT)])
    assert model.calls == 4 and run['status'] == 'partial'
    assert len(run['report']['contacts']) == 1
    error = next(e for e in store.events('one', run['id']) if e['kind'] == 'tool_error' and e['payload']['step'] == 4)
    assert 'submit_research only' in error['payload']['message']


def test_no_accepted_items_after_repair_is_partial_not_success(tmp_path):
    _, run, model = run_research(tmp_path, 'recruiter', [
        ('search_sources', {'query': 'Acme Systems recruiter'}),
        ('read_sources', {'source_ids': [source_id(PERSON_URL)]}),
        ('submit_research', {'contacts': [contact(name='Alex Missing')]}),
        ('submit_research', {'contacts': []}),
    ], rows=[row(PERSON_URL, PERSON_TEXT)])
    assert model.calls == 4 and run['status'] == 'partial'
    assert run['report']['contacts'] == [] and run['report']['rejections']


def test_company_valid_finding_survives_unread_sibling(tmp_path):
    invalid = finding()
    invalid['claim'] = 'Another unverified company claim.'
    invalid['citations'] = [{'source_id': 'unread-source', 'quote': 'Unverified claim.'}]
    _, run, _ = run_research(tmp_path, 'company', [
        ('search_sources', {'query': 'Acme Systems company'}),
        ('read_sources', {'source_ids': [source_id(URL)]}),
        ('submit_research', {'findings': [finding(), invalid]}),
        ('submit_research', {'findings': [finding(), invalid]}),
    ])
    assert run['status'] == 'partial'
    assert len(run['report']['findings']) == 1
    assert 'unread-source' in run['report']['rejections'][0]['message']


@pytest.mark.parametrize('valid_replacement', [True, False])
def test_repair_id_resolves_changed_claim_only_after_validation(tmp_path, valid_replacement):
    from career_agent.research import normalized, validate_submission_items
    invalid = finding()
    invalid['claim'] = 'A broad original claim requiring correction.'
    invalid['citations'] = [{'source_id': 'unread-source', 'quote': 'Unverified claim.'}]
    pages = {source_id(URL): checked_source(row(), TEXT)}
    _, errors, _, _ = validate_submission_items({'findings': [invalid]}, 'company', JOB, pages)
    original_key = 'findings:' + normalized(invalid['claim'])
    replacement = {**finding(), 'repair_id': errors[original_key]['repair_id']}
    if not valid_replacement:
        replacement['citations'] = invalid['citations']
    _, run, model = run_research(tmp_path, 'company', [
        ('search_sources', {'query': 'Acme Systems company'}),
        ('read_sources', {'source_ids': [source_id(URL)]}),
        ('submit_research', {'findings': [invalid]}),
        ('submit_research', {'findings': [replacement]}),
    ])
    assert model.calls == 4
    if valid_replacement:
        assert run['status'] == 'completed'
        assert run['report']['rejections'] == []
        assert len(run['report']['findings']) == 1
        assert 'repair_id' not in run['report']['findings'][0]
    else:
        assert run['status'] == 'partial'
        assert run['report']['findings'] == []
        assert original_key in [r['key'] for r in run['report']['rejections']]


def test_markdown_contact_evidence_ids_resolve_without_quote_retyping(tmp_path):
    from career_agent.research_sources import source_evidence
    text = '# Jane Example\n\n**Headline:** Talent Acquisition Partner\n\n## Experience\n\n- **Talent Acquisition Partner** at Acme Systems (May 2023 to present)\n\nThis is the publicly observed professional profile.'
    page = checked_source(row(PERSON_URL, text), text)
    excerpts = source_evidence(page)
    selected = [e for e in excerpts if 'Jane Example' in e['quote'] or 'at Acme Systems' in e['quote']]
    person = contact(citations=[{'source_id': page['id'], 'evidence_id': e['evidence_id']} for e in selected])
    store, run, model = run_research(tmp_path, 'recruiter', [
        ('search_sources', {'query': 'Acme Systems recruiter'}),
        ('read_sources', {'source_ids': [page['id']]}),
        ('submit_research', {'contacts': [person]}),
    ], rows=[row(PERSON_URL, text)])
    assert run['status'] == 'completed' and model.calls == 3
    citations = run['report']['contacts'][0]['citations']
    assert [c['quote'] for c in citations] == [e['quote'] for e in selected]
    assert all(c['quote'] in text for c in citations)
    read = next(e['payload']['result']['pages'][0] for e in store.events('one', run['id']) if e['kind'] == 'tool_result' and e['payload']['tool'] == 'read_sources')
    assert 'content' not in read and read['evidence'] == excerpts


@pytest.mark.parametrize('alteration', ['unread', 'wrong_source', 'invented'])
def test_evidence_ids_cannot_bypass_read_or_source_binding(alteration):
    from career_agent.research_sources import source_evidence
    page = checked_source(row(), TEXT)
    other = checked_source(row(PERSON_URL, TEXT), TEXT)
    evidence_id = source_evidence(page)[0]['evidence_id']
    if alteration == 'unread': page['read_status'] = 'not_read'
    if alteration == 'wrong_source': evidence_id = source_evidence(other)[0]['evidence_id']
    if alteration == 'invented': evidence_id = 'e:invented'
    item = {**finding(), 'citations': [{'source_id': page['id'], 'evidence_id': evidence_id}]}
    with pytest.raises(ValueError):
        validate_report(ResearchSubmission(findings=[item]), 'company', JOB, {page['id']: page})


def test_citation_requires_exactly_one_selector():
    from career_agent.research_models import Citation
    with pytest.raises(ValueError): Citation(source_id='source')
    with pytest.raises(ValueError): Citation(source_id='source', evidence_id='e:example', quote='An exact quote.')


def test_evidence_excerpts_are_deterministic_exact_and_bounded():
    from career_agent.research_sources import source_evidence
    text = '# Jo Li\n\n**Current role:** Recruiter at Acme Systems.\n\n' + '\n\n'.join(f'Paragraph {i}: ' + 'word ' * 150 for i in range(70))
    page = {**row(PERSON_URL, text), 'read_status': 'page_checked'}
    evidence = source_evidence(page)
    assert evidence == source_evidence(page)
    assert len(evidence) <= 40 and sum(len(e['quote']) for e in evidence) <= 8000
    assert all(8 <= len(e['quote']) <= 600 and e['quote'] in text for e in evidence)
    assert '# Jo Li' in evidence[0]['quote']
    assert source_evidence({**page, 'read_status': 'unreadable'}) == []


def test_id_citation_still_requires_contact_name_title_and_employer():
    from career_agent.research_sources import source_evidence
    text = '# Jane Example\n\n**Current role:** Talent Acquisition Partner\n\nThis public profile does not identify any current employer, despite showing a recruiting title.'
    page = checked_source(row(PERSON_URL, text), text)
    citations = [{'source_id': page['id'], 'evidence_id': e['evidence_id']} for e in source_evidence(page)]
    with pytest.raises(ValueError, match='affiliation'):
        validate_report(ResearchSubmission(contacts=[contact(citations=citations)]), 'recruiter', JOB, {page['id']: page})

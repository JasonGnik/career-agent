import json

import pytest
from fastapi.testclient import TestClient

from career_agent.api import LOCAL_SCOPE, create_app
from career_agent.ats_drafting import Answer
from career_agent.ats_schema import FormField, parse_posting
from career_agent.deck_offline import fixture_schema, seed
from career_agent.finder.backlog import Backlog
from career_agent.providers import ModelReply

FACTS = '/apply-deck/missing-facts'
QUESTION = 'Describe a reporting tool you built.'
NOTES = 'um, I built a reporting tool for invoices'
PARAGRAPH = 'I built a reporting tool for invoices.'
BODY = {'finder_id': 1, 'version': 1, 'field_id': 'story'}


def details(client):
    return [client.get(f"/apply-deck/{card['finder_id']}/detail").json()
            for card in client.get('/apply-deck').json()['cards']]


def add_card(store, finder_id, label=QUESTION, kind='textarea', options=(), **changes):
    url = f'https://job-boards.greenhouse.io/example/jobs/{finder_id}'
    form = fixture_schema(parse_posting(url))
    form.fields = [FormField(id='story', name='story', label=label, type=kind, raw_type=kind,
                             required=True, options=options)]
    card = dict(finder_id=finder_id, status='needs_you', version=1,
                job=dict(company=f'Studio {finder_id}', url=url, title='Engineer', description='Work on reports.'),
                answers={'story': Answer().model_dump()}, form=form.model_dump(), letter='')
    store.put(LOCAL_SCOPE, 'apply_card', f'finder-{finder_id}', {**card, **changes})


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path / 'deck-offline')
    store = app.state.store
    Backlog(store, LOCAL_SCOPE)
    seed(store, LOCAL_SCOPE)
    add_card(store, 1)
    return TestClient(app)


def stub_provider(monkeypatch, provider='anthropic', *, paragraph=PARAGRAPH, verdict='supported', on_check=None):
    calls = []

    class Provider:
        def __init__(self, *args, **kwargs):
            pass

        def generate(self, messages, tools, system, **kwargs):
            name = tools[0]['name']
            data = json.loads(messages[0]['content'])
            calls.append((name, data))
            if name == 'condense_answer':
                result = {'answer': paragraph}
            else:
                if on_check:
                    on_check()
                result = {'claims': [{'text': data['line'], 'fact_ids': ['notes'], 'types': ['plain'],
                                      'reason': 'Compared notes.', 'verdict': verdict}]}
            return ModelReply([dict(type='tool_use', name=name, id='result', input=result)])

    adapter = {'anthropic': 'career_agent.providers.AnthropicProvider',
               'openai': 'career_agent.openai_provider.OpenAIProvider',
               'codex': 'career_agent.codex_provider.CodexProvider',
               'claude': 'career_agent.codex_provider.ClaudeProvider'}
    monkeypatch.setenv('CAREER_MODEL_PROVIDER', provider)
    monkeypatch.setattr(adapter[provider], Provider)
    return calls


@pytest.mark.parametrize('provider', ['openai', 'anthropic', 'codex', 'claude'])
def test_dictation_is_checked_saved_and_reused_without_an_approval(client, monkeypatch, provider):
    store = client.app.state.store
    calls = stub_provider(monkeypatch, provider)
    add_card(store, 2, 'Please describe a reporting tool you built?')
    facts = client.get(FACTS).json()['facts']
    assert len(facts) == 1 and facts[0]['count'] == 2 and facts[0]['can_dictate']
    assert set(facts[0]['companies']) == {'Studio 1', 'Studio 2'}
    scoped, = client.get(FACTS, params={'finder_id': 2}).json()['facts']
    assert scoped['finder_id'] == 2 and scoped['companies'] == ['Studio 2']
    assert calls == []
    result = client.post(FACTS, json={**BODY, 'raw_thoughts': NOTES})
    assert result.json() == {'answer': PARAGRAPH}
    assert calls[0][1]['notes'] == NOTES
    assert calls[1][0] == 'check_atomic_claims'
    assert calls[1][1]['cited_facts'][0]['quote'] == NOTES
    add_card(store, 3)
    assert client.get(FACTS).json() == {'facts': []}
    cards = details(client)
    assert len(cards) == 3
    for card in cards:
        assert card['status'] == 'ready' and not card['missing']
        assert card['answers']['story']['value'] == PARAGRAPH
        assert card['answers']['story']['needs_review']
    assert len(calls) == 2
    assert not store.all(LOCAL_SCOPE, 'apply_answer')
    assert not store.all(LOCAL_SCOPE, 'question_bank')
    assert not store.all(LOCAL_SCOPE, 'submission_attempt')
    profile = client.get('/profile').json()
    fact = next(f for f in profile['facts'] if f['quote'] == NOTES)
    assert fact['value'] == PARAGRAPH
    assert client.post(FACTS, json={**BODY, 'raw_thoughts': NOTES}).status_code == 409
    assert len(calls) == 2


def test_select_a_profile_example_without_a_provider(client):
    fact, = client.get(FACTS).json()['facts']
    assert fact['drafts'] == ['Built a sample reporting tool']
    assert client.post(FACTS, json={**BODY, 'choice': 'Made up a result.'}).status_code == 409
    result = client.post(FACTS, json={**BODY, 'choice': fact['drafts'][0]})
    assert result.json() == {'answer': 'Built a sample reporting tool'}
    assert details(client)[0]['answers']['story']['value'] == result.json()['answer']


def test_answers_map_to_each_employers_option_values(client):
    store = client.app.state.store
    label = 'Do you have experience with spreadsheets?'
    for i in (1, 2):
        add_card(store, i, label, 'single_select', options=[dict(label='Yes', value=f'y{i}'), dict(label='No', value=f'n{i}')])
    fact, = client.get(FACTS).json()['facts']
    assert not fact['can_dictate'] and fact['options'] == ['Yes', 'No']
    assert client.post(FACTS, json={**BODY, 'choice': 'Yes'}).status_code == 200
    assert client.get(FACTS).json()['facts'] == []
    for card in details(client):
        assert card['answers']['story']['value'] == f"y{card['finder_id']}"


@pytest.mark.parametrize('label', ['I consent to communications', 'Gender', 'Are you legally authorized to work here?'])
def test_personal_decisions_stay_with_the_employer_form(client, label):
    add_card(client.app.state.store, 1, label, 'boolean')
    assert client.get(FACTS).json()['facts'] == []
    assert client.post(FACTS, json={**BODY, 'choice': 'Yes'}).status_code == 409


def test_motivations_stay_out_of_interview_and_card_prompts(client):
    for i in (1, 2):
        add_card(client.app.state.store, i, 'Why this role?')
    assert client.get(FACTS).json() == {'facts': [], 'company_drafts_pending': True}
    assert client.get(FACTS, params={'finder_id': 2}).json() == {'facts': []}


@pytest.mark.parametrize('failure', ['unsupported', 'invented-number', 'race', 'submitted'])
def test_unverified_or_stale_answers_cannot_change_profile_or_card(client, monkeypatch, failure):
    store = client.app.state.store
    before = client.get('/profile').json()
    if failure == 'submitted':
        store.put(LOCAL_SCOPE, 'application', 'finder-1', {'status': 'submitted', 'submitted_at': '2025-09-01'})
    calls = stub_provider(monkeypatch, verdict='unsupported' if failure == 'unsupported' else 'supported',
                          paragraph='I managed 400 people.' if failure == 'invented-number' else PARAGRAPH,
                          on_check=(lambda: add_card(store, 1, version=2)) if failure == 'race' else None)
    result = client.post(FACTS, json={**BODY, 'raw_thoughts': NOTES})
    assert result.status_code == 409
    if failure == 'submitted':
        assert calls == []
    assert client.get('/profile').json() == before
    assert not store.get(LOCAL_SCOPE, 'apply_card', 'finder-1')['answers']['story']['value']


def test_examples_require_relevant_evidence_and_keep_distinct_skills_apart(client):
    store = client.app.state.store
    add_card(store, 1, 'Describe a C++ reporting tool you built.')
    add_card(store, 2, 'Describe a C# reporting tool you built.')
    facts = client.get(FACTS).json()['facts']
    assert len(facts) == 2 and all(not fact['drafts'] for fact in facts)


def test_corrections_refresh_every_draft_and_cannot_bypass_review(client):
    store = client.app.state.store
    add_card(store, 2)
    draft = client.get(FACTS).json()['facts'][0]['drafts'][0]
    assert client.post(FACTS, json={**BODY, 'choice': draft}).is_success
    fact = next(f for f in client.get('/profile').json()['facts'] if f['quote'] == draft)
    assert client.patch('/profile/facts/' + fact['id'], json={'answer': 'I tested the tool.'}).is_success
    cards = details(client)
    assert all(card['answers']['story']['value'] == 'I tested the tool.' for card in cards)
    assert client.post('/apply-deck/1/decision', json={'action': 'accept', 'version': 2}).status_code == 409
    assert client.delete('/profile/facts/' + fact['id']).status_code == 409
    current = next(f for f in client.get('/profile').json()['facts'] if f['value'] == 'I tested the tool.')
    assert client.delete('/profile/facts/' + current['id']).is_success
    assert client.get(FACTS).json()['facts'][0]['count'] == 2


def test_no_ai_postings_do_not_reuse_dictation(client, monkeypatch):
    store = client.app.state.store
    stub_provider(monkeypatch)
    assert client.post(FACTS, json={**BODY, 'raw_thoughts': NOTES}).is_success
    add_card(store, 2)
    card = store.get(LOCAL_SCOPE, 'apply_card', 'finder-2')
    card['job']['description'] = 'Do not use AI in your application.'
    store.put(LOCAL_SCOPE, 'apply_card', 'finder-2', card)
    assert not client.get(FACTS).json()['facts']
    second = next(c for c in details(client) if c['finder_id'] == 2)
    assert second['answers']['story']['value'] is None


def test_one_open_question_across_paraphrases_and_correction(client):
    store = client.app.state.store
    for i, label in enumerate(('Have you taken the GRE?', 'Did you sit the GRE?'), 1):
        add_card(store, i, label, 'single_select', options=[
            dict(label='Yes', value=f'y{i}'), dict(label='No', value=f'n{i}')])
    fact, = client.get(FACTS).json()['facts']
    assert fact['count'] == 2
    assert client.post(FACTS, json={**BODY, 'choice': 'Yes'}).is_success
    assert not client.get(FACTS).json()['facts']
    cards = details(client)
    for card in cards:
        answer = card['answers']['story']
        assert answer['value'] == f"y{card['finder_id']}"
        assert answer['evidence'][0]['original_question'] == 'Have you taken the GRE?'
    fact_id = cards[0]['answers']['story']['evidence'][0]['id']
    assert client.patch('/profile/facts/' + fact_id, json={'answer': 'No'}).is_success
    for card in details(client):
        assert card['answers']['story']['value'] == f"n{card['finder_id']}"


def test_optional_only_questions_remain_available_on_their_card(client):
    store = client.app.state.store
    card = store.get(LOCAL_SCOPE, 'apply_card', 'finder-1')
    card['form']['fields'][0]['required'] = False
    store.put(LOCAL_SCOPE, 'apply_card', 'finder-1', card)
    assert client.get(FACTS).json()['facts'] == []
    optional, = client.get(FACTS, params={'finder_id': 1}).json()['facts']
    assert not optional['required']
    add_card(store, 2)
    shared, = client.get(FACTS).json()['facts']
    assert shared['required'] and shared['count'] == 2


def save_entries(client, *pairs):
    return client.post(FACTS, json={'entries': [dict(token=p['token'], value=v) for p, v in pairs]})


def test_interview_options_use_local_ids_and_cite_one_ledger_fact(client):
    store = client.app.state.store
    for i in (1, 2):
        add_card(store, i, 'Preferred contact method', 'single_select',
                 options=[dict(label='Email ', value=f'e{i}'), dict(label='Phone', value=f'p{i}')])
    question, = client.get(FACTS).json()['facts']
    assert question['cards'] == question['required_count'] == 2
    assert save_entries(client, (question, 'e1')).status_code == 409
    saved = save_entries(client, (question, 'Email')).json()
    assert saved['fields'] == saved['cards'] == 2
    assert save_entries(client, (question, 'Phone')).status_code == 409
    ids = set()
    for card in details(client):
        answer = card['answers']['story']
        assert answer['value'] == f"e{card['finder_id']}"
        ids.add(answer['evidence'][0]['id'])
    fact_id, = ids
    fact = next(f for f in client.get('/profile').json()['facts'] if f['id'] == fact_id)
    assert fact['source_kind'] == 'interview' and fact['quote'] == 'Email'
    assert client.patch('/profile/facts/' + fact_id, json={'answer': 'Phone'}).is_success
    assert {c['answers']['story']['value'] for c in details(client)} == {'p1', 'p2'}


def test_interview_history_distinguishes_positions_and_school(client):
    store = client.app.state.store
    for i, (section, name) in enumerate([('Employment', 'end-date-month-0'), ('Employment', 'end-date-month-1'),
                                         ('Education', 'end-month--0'), ('Employment', 'end-date-month-0')], 1):
        add_card(store, i, 'End date month', 'text')
        card = store.get(LOCAL_SCOPE, 'apply_card', f'finder-{i}')
        card['form']['fields'][0].update(name=name, section=section)
        store.put(LOCAL_SCOPE, 'apply_card', f'finder-{i}', card)
    first, *others = client.get(FACTS).json()['facts']
    assert first['required_count'] == 2 and len(others) == 2
    assert save_entries(client, (first, '13')).status_code == 409
    assert save_entries(client, (first, '08')).is_success
    assert {c['finder_id']: c['answers']['story']['value'] for c in details(client)} == {
        1: '08', 2: None, 3: None, 4: '08'}


def test_numeric_skills_partial_save_and_stale_schema(client):
    store = client.app.state.store
    for i, skill in enumerate(['Python', 'SQL', 'SQL'], 1):
        add_card(store, i, f'How many years of experience do you have with {skill}?', 'number')
    bundle, = client.get(FACTS).json()['facts']
    sql, python = bundle['parts']
    assert sql['format'] == python['format'] == 'years'
    assert save_entries(client, (sql, '4'), (python, '-1')).status_code == 409
    assert all(not c['answers']['story']['value'] for c in details(client))
    assert save_entries(client, (sql, '4')).json()['fields'] == 2
    assert [q['label'] for q in client.get(FACTS).json()['facts']] == [python['label']]
    add_card(store, 1, 'How many years of experience do you have with Java?', 'number', version=2)
    assert save_entries(client, (python, '4')).status_code == 409


def test_calendar_date_requires_valid_iso_date(client):
    add_card(client.app.state.store, 1, 'When did you finish the course?', 'date')
    q, = client.get(FACTS).json()['facts']
    assert save_entries(client, (q, '2024-02-30')).status_code == 409
    assert save_entries(client, (q, '2024-02-29')).is_success
    assert details(client)[0]['answers']['story']['value'] == '2024-02-29'


def test_repeated_confirmations_only_change_named_jobs(client):
    store = client.app.state.store
    for i in (1, 2, 3, 4):
        add_card(store, i, 'I consent to recording', 'single_select',
                 options=[dict(label='Yes', value=f'y{i}'), dict(label='No', value=f'n{i}')])
        card = store.get(LOCAL_SCOPE, 'apply_card', f'finder-{i}')
        if i != 3:
            card['job']['company'] = 'Studio'
        if i == 4:
            card['form']['fields'][0]['description'] = 'Recordings may be retained indefinitely.'
        store.put(LOCAL_SCOPE, 'apply_card', f'finder-{i}', card)
    before = client.get('/profile').json()['facts']
    result = client.get(FACTS).json()
    assert result['facts'] == []
    q, = result['repeated_confirmations']
    assert q['cards'] == 2 and q['confirm'] and len(q['jobs']) == 2
    assert save_entries(client, (q, 'Yes')).status_code == 409
    endpoint = '/apply-deck/repeated-confirmations'
    body = dict(token=q['token'], value='No')
    assert client.post(endpoint, json=body).json()['cards'] == 2
    assert client.post(endpoint, json=body).status_code == 409
    assert client.get('/profile').json()['facts'] == before
    private = store.all(LOCAL_SCOPE, 'card_answer')
    assert {(r['source_ref'], r['quote']) for r in private} == {('finder-1/story', 'No'), ('finder-2/story', 'No')}
    assert not store.all(LOCAL_SCOPE, 'apply_answer')
    assert not store.all(LOCAL_SCOPE, 'submission_attempt')
    assert {c['finder_id']: c['answers']['story']['value'] for c in details(client)} == {
        1: 'n1', 2: 'n2', 3: None, 4: None}


@pytest.mark.parametrize('label', ['Agreement to Arbitrate', 'I certify this application is complete.'])
def test_incomplete_terms_and_document_certifications_stay_on_card(client, label):
    store = client.app.state.store
    for i in (1, 2):
        add_card(store, i, label, 'boolean')
        card = store.get(LOCAL_SCOPE, 'apply_card', f'finder-{i}')
        card['job']['company'] = 'Studio'
        store.put(LOCAL_SCOPE, 'apply_card', f'finder-{i}', card)
    assert client.get(FACTS).json() == {'facts': []}


def test_ambiguous_saved_answers_stay_in_card_review_not_the_interview(client):
    from career_agent.deck_answers import answer_key
    from career_agent.store import now

    store = client.app.state.store
    question = 'Are you legally authorized to work in the United States?'
    for i in (1, 2):
        add_card(store, i, question, 'single_select', options=[
            dict(label='Authorized for any employer', value='any'),
            dict(label='Authorized for my current employer only', value='current')])
        card = store.get(LOCAL_SCOPE, 'apply_card', f'finder-{i}')
        card["job"].update(company="Studio", location="United States")
        store.put(LOCAL_SCOPE, 'apply_card', f'finder-{i}', card)
    assert len(client.get(FACTS).json()['repeated_confirmations']) == 1
    store.put(LOCAL_SCOPE, 'apply_answer', answer_key('work_authorization:United States'),
              dict(question='Are you authorized to work in the US?', answer='Yes', finder_id=3, approved_at=now()))
    assert client.get(FACTS).json() == {'facts': []}
    for card in details(client):
        assert not card['answers']['story']['value']
        assert card['status'] == 'needs_you'


@pytest.mark.parametrize('prior', [None, 'Older answer'])
def test_saved_card_edits_are_cited_in_future_drafts_and_retain_corrections(client, prior):
    from career_agent.deck_answers import draft_answers, load_profile, memory_key
    from career_agent.ats_schema import ApplicationForm

    store = client.app.state.store
    add_card(store, 2)
    second = store.get(LOCAL_SCOPE, 'apply_card', 'finder-2')
    profile, files, settings = load_profile(store, LOCAL_SCOPE)

    def draft():
        answers, _ = draft_answers(store, LOCAL_SCOPE, ApplicationForm.model_validate(second['form']),
                                   second['job'], profile, files, settings)
        return answers['story']

    if prior:
        field = ApplicationForm.model_validate(second['form']).fields[0]
        key = memory_key(field, second['job']['company'])
        store.put(LOCAL_SCOPE, 'apply_answer', key, dict(question=QUESTION, answer=prior, finder_id=3,
                                                       approved_at='2020-01-01T00:00:00+00:00'))
    assert draft().value == prior
    for version, text in enumerate(['I built a prototype.', 'I tested two prototypes.'], 1):
        client.post('/apply-deck/1/decision', json={
            'action': 'save', 'edits': {'story': text}, 'version': version}).raise_for_status()
        result = draft()
        assert result.value == text and result.needs_review
        citation, = result.evidence
        assert citation['source_ref'] == 'finder-1/story' and citation['source_kind'] == 'card_edit'
        assert client.get('/apply-deck/2/detail').json()['answers']['story']['value'] == text
        assert not client.get(FACTS).json()['facts']
    facts = [f for f in client.get('/profile').json()['facts'] if f['source_kind'] == 'card_edit']
    assert [f['status'] for f in facts] == ['superseded', 'active']
    assert [r['answer'] for r in store.all(LOCAL_SCOPE, 'apply_answer')] == ([prior] if prior else [])


def test_relocation_and_office_preference_spans_jobs_and_future_cards(client):
    from career_agent.intake_claims import OFFICE_KEY, OFFICE_QUESTION

    store = client.app.state.store
    add_card(store, 1, 'Are you willing to relocate to Austin?', 'boolean')
    add_card(store, 2, 'Can you come into the office 3 days a week?', 'single_select',
             options=[dict(label='Yes', value='a2'), dict(label='No', value='b2')])
    q, = client.get(FACTS).json()['facts']
    assert q['label'] == OFFICE_QUESTION and q['required_count'] == 2
    assert save_entries(client, (q, 'No')).status_code == 409
    assert save_entries(client, (q, 'Yes')).json()['fields'] == 2
    add_card(store, 3, 'Are you comfortable with a hybrid schedule in Chicago?', 'boolean')
    assert client.get(FACTS).json()['facts'] == []
    fact, = [f for f in client.get('/profile').json()['facts'] if f['key'] == OFFICE_KEY]
    assert fact['source_ref'] == OFFICE_QUESTION and fact['quote'] == 'Yes'
    answers = {c['finder_id']: c['answers']['story'] for c in details(client)}
    assert {i: a['value'] for i, a in answers.items()} == {1: 'Yes', 2: 'a2', 3: 'Yes'}
    assert {a['evidence'][0]['id'] for a in answers.values()} == {fact['id']}


def test_job_specific_workplace_decisions_are_never_promoted(client):
    from career_agent.intake_claims import OFFICE_REVIEW

    store = client.app.state.store
    add_card(store, 1, 'Are you willing to relocate to Austin?', 'boolean')
    q, = client.get(FACTS).json()['facts']
    assert save_entries(client, (q, OFFICE_REVIEW)).json()['fields'] == 0
    add_card(store, 2, 'Are you comfortable working in person five days a week?', 'boolean')
    assert not client.get(FACTS).json()['facts']
    assert all(not c['answers']['story']['value'] for c in details(client))
    assert client.get(FACTS, params={'finder_id': 1}).json()['facts']


@pytest.mark.parametrize('label', [
    'Are you able to travel to our office every weekend?',
    'Are you authorized to work in our office without visa sponsorship?',
    'Are you currently located in Austin and willing to work in office?',
    'Are you willing to relocate to the office at your own expense?',
    'Are you willing to work in the office without relocation assistance?',
    'Are you able to work on site and attend night shifts?',
])
def test_workplace_preference_does_not_cover_other_requirements(label):
    from career_agent.intake_claims import office_preference
    field = FormField(id='q', name='q', label=label, type='boolean', raw_type='boolean', required=True)
    assert not office_preference(field)


def test_interviewed_before_is_one_fact_per_employer(client):
    store = client.app.state.store
    for i, label in enumerate(('Have you ever interviewed at Studio before?', 'Have you interviewed with us?',
                                'Have you interviewed with us?'), 1):
        add_card(store, i, label, 'boolean')
        if i < 3:
            card = store.get(LOCAL_SCOPE, 'apply_card', f'finder-{i}')
            card['job']['company'] = 'Studio'
            store.put(LOCAL_SCOPE, 'apply_card', f'finder-{i}', card)
    q, = client.get(FACTS).json()['facts']
    combined, individual = q['parts']
    assert combined['count'] == 2 and individual['count'] == 1
    assert save_entries(client, (combined, 'No')).json()['fields'] == 2
    remaining, = client.get(FACTS).json()['facts']
    assert remaining['companies'] == ['Studio 3']


def test_first_education_start_year_is_asked_once(client):
    store = client.app.state.store
    for i in (1, 2):
        add_card(store, i, 'Start date year', 'number')
        card = store.get(LOCAL_SCOPE, 'apply_card', f'finder-{i}')
        card['form']['fields'][0].update(name='start-year--0', section='Education')
        store.put(LOCAL_SCOPE, 'apply_card', f'finder-{i}', card)
    question, = client.get(FACTS).json()['facts']
    assert question['count'] == 2 and 'job_specific' not in question
    assert save_entries(client, (question, '2020')).json()['fields'] == 2
    assert all(c['answers']['story']['value'] == '2020' for c in details(client))

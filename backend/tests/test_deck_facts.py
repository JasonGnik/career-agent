import json
from datetime import date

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
PREVIEW = '/apply-deck/1/draft-answer'
REQUEST = {'version': 1, 'field_id': 'story', 'notes': NOTES}


def details(client):
    return [client.get(f"/apply-deck/{card['finder_id']}/detail").json()
            for card in client.get('/apply-deck').json()['cards']]


def add_card(store, finder_id, label=QUESTION, kind='textarea', options=(), *, scope=LOCAL_SCOPE, **changes):
    url = f'https://job-boards.greenhouse.io/example/jobs/{finder_id}'
    form = fixture_schema(parse_posting(url))
    form.fields = [FormField(id='story', name='story', label=label, type=kind, raw_type=kind,
                             required=True, options=options)]
    card = dict(finder_id=finder_id, status='needs_you', version=1,
                job=dict(company=f'Studio {finder_id}', url=url, title='Engineer', description='Work on reports.'),
                answers={'story': Answer().model_dump()}, form=form.model_dump(), letter='')
    store.put(scope, 'apply_card', f'finder-{finder_id}', {**card, **changes})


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


def test_draft_preview_uses_notes_profile_and_style_then_saves_the_reviewed_text(client, monkeypatch):
    store = client.app.state.store
    store.episode(LOCAL_SCOPE, 'previous', 'project',
                  dict(category='project', question=QUESTION, company='Private Studio',
                       answer='I built it with Zephyr.', user_edited=True), agent='submitted_voice')
    sample = 'I usually start by asking a few questions.'
    store.put(LOCAL_SCOPE, 'settings', 'interview', {'turns': [{'message': sample, 'changes': ['skills']}]})
    calls = stub_provider(monkeypatch)
    assert details(client)[0]['note_draft_ids'] == ['story']
    assert client.get(FACTS, params={'finder_id': 1}).json()['facts'][0]['can_polish']
    before = client.get('/profile').json()
    assert client.post(PREVIEW, json=REQUEST).json() == {'answer': PARAGRAPH}
    (_, writer), (check, audit) = calls
    assert writer['notes'] == NOTES and writer['voice_sample'] == sample
    assert writer['voice_examples'] and 'Zephyr' not in json.dumps(calls)
    assert any(f['value'] == 'Built a sample reporting tool' for f in writer['facts'])
    assert check == 'check_atomic_claims'
    assert {f['id'] for f in audit['cited_facts']} == {'notes', *(f['id'] for f in writer['facts'])}
    assert client.get('/profile').json() == before
    assert details(client)[0]['answers']['story']['value'] == 'I built a sample reporting tool.'
    edited = 'I built a tool to report on invoices.'
    assert client.post(FACTS, json={**BODY, 'edited_answer': edited}).json() == {'answer': edited}
    assert details(client)[0]['answers']['story']['value'] == edited
    assert len(calls) == 2


@pytest.mark.parametrize('failure', ['no-ai', 'submitted', 'numeric', 'unknown', 'stale', 'unsupported', 'race'])
def test_drafting_notes_rejects_ineligible_or_unverified_previews(client, monkeypatch, failure):
    store = client.app.state.store
    if failure == 'no-ai':
        card = store.get(LOCAL_SCOPE, 'apply_card', 'finder-1')
        card['job']['description'] = 'Do not use AI in your application.'
        store.put(LOCAL_SCOPE, 'apply_card', 'finder-1', card)
    if failure == 'submitted':
        add_card(store, 1, status='submitted')
    if failure == 'numeric':
        add_card(store, 1, 'How many years of experience?', 'number')
    calls = stub_provider(monkeypatch, verdict='unsupported' if failure == 'unsupported' else 'supported',
                          on_check=(lambda: add_card(store, 1, version=2)) if failure == 'race' else None)
    payload = {**REQUEST, 'field_id': 'other' if failure == 'unknown' else 'story', 'version': 2 if failure == 'stale' else 1}
    assert client.post(PREVIEW, json=payload).status_code == 409
    assert len(calls) == (2 if failure in ('unsupported', 'race') else 0)
    assert not store.get(LOCAL_SCOPE, 'apply_card', 'finder-1')['answers']['story']['value']


@pytest.mark.parametrize('provider', ['openai', 'anthropic', 'codex', 'claude'])
def test_dictation_is_checked_saved_and_reused_without_an_approval(client, monkeypatch, provider):
    store = client.app.state.store
    calls = stub_provider(monkeypatch, provider)
    add_card(store, 2, 'Please describe a reporting tool you built?')
    facts = client.get(FACTS).json()['facts']
    assert len(facts) == 1 and facts[0]['count'] == 2 and facts[0]['can_draft']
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


@pytest.mark.parametrize('enabled', [False, True])
def test_linkedin_is_asked_once_and_applied_to_future_cards(client, monkeypatch, enabled):
    store = client.app.state.store
    if enabled:
        setup_fill(store, monkeypatch)
    add_card(store, 1, 'LinkedIn Profile', 'url')
    add_card(store, 2, 'LinkedIn URL', 'text')
    monkeypatch.setattr('career_agent.deck_facts.condense', lambda *a: pytest.fail('A URL needs no drafting'))
    if enabled:
        monkeypatch.setattr('career_agent.answer_fill.request_answers', lambda *a, **kw:
                            ([], dict(input_tokens=100, output_tokens=20)))
        client.post('/apply-deck/1/draft-answers').raise_for_status()
    group, = client.get(FACTS).json()['facts']
    assert group['count'] == 2 and not group['can_draft']
    assert client.post(FACTS, json={'entries': [{
        'token': group['token'], 'value': 'https://example.test/in/taylor'}]}).status_code == 409
    url = 'https://www.linkedin.com/in/taylor-test'
    result = client.post(FACTS, json={'entries': [{'token': group['token'], 'value': url}]})
    assert result.is_success and result.json()['fields'] == 2
    assert client.get('/profile').json()['application_profile']['linkedin_url'] == url
    add_card(store, 3, 'LinkedIn', 'textarea')
    assert client.get(FACTS).json()['facts'] == []
    assert {c['answers']['story']['value'] for c in details(client)} == {url}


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
    assert not fact['can_draft'] and fact['options'] == ['Yes', 'No']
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
    assert client.get(FACTS).json() == {'facts': []}
    for card in details(client):
        answer = card['answers']['story']
        assert answer['needs_review'] and card['job']['company'] in answer['value']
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
    snapshot = client.get('/apply-deck/1/detail').json()['review_snapshot']
    fact = next(f for f in client.get('/profile').json()['facts'] if f['quote'] == draft)
    assert client.patch('/profile/facts/' + fact['id'], json={'answer': 'I tested the tool.'}).is_success
    cards = details(client)
    assert all(card['answers']['story']['value'] == 'I tested the tool.' for card in cards)
    stale = {'action': 'accept', 'version': 2, 'reviewed_snapshot': snapshot}
    assert client.post('/apply-deck/1/decision', json=stale).status_code == 409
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


def test_unanswered_optional_questions_are_omitted_from_card_and_interview(client):
    store = client.app.state.store
    card = store.get(LOCAL_SCOPE, 'apply_card', 'finder-1')
    card['form']['fields'][0]['required'] = False
    store.put(LOCAL_SCOPE, 'apply_card', 'finder-1', card)
    assert client.get(FACTS).json()['facts'] == []
    assert client.get(FACTS, params={'finder_id': 1}).json()['facts'] == []
    add_card(store, 2)
    shared, = client.get(FACTS).json()['facts']
    assert shared['required'] and shared['count'] == 1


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
    assert all(c['answers']['story']['value'] is None and c['answers']['story']['needs_review'] for c in details(client))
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
        1: 'n1', 2: 'n2', 3: 'y3', 4: 'y4'}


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
        assert card['answers']['story']['needs_review']
        assert card['answers']['story']['source'] == 'answer memory'
        assert card['answers']['story']['value'] is None
        assert card['missing'] == [['story']]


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
    assert all(c['answers']['story']['needs_review'] for c in details(client))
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
            if i == 1:
                card['form']['fields'][0].update(description='Select...', type='single_select',
                                               options=[dict(value=v, label=v) for v in ('Yes', 'No')])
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


@pytest.mark.parametrize('original, later, value', [
    ('What type of implementations have you primarily managed?',
     'Which kinds of implementations have you mainly led?',
     'I primarily managed CRM migrations and payroll rollouts.'),
    ('What is your CRM / Salesforce experience level?',
     'How would you rate your Salesforce proficiency?',
     'Advanced'),
])
def test_answer_memory_reuses_a_fact_across_jobs_and_keeps_profiles_separate(client, monkeypatch, original, later, value):
    from fastapi import FastAPI

    from career_agent.deck_api import deck_router
    from career_agent.deck_views import DeckViews

    monkeypatch.setenv('CAREER_ALLOW_LIVE', '0')
    store = client.app.state.store
    add_card(store, 1, original, 'text')
    add_card(store, 2, later, 'text')
    other_scope = 'synthetic-second-profile'
    add_card(store, 1, later, 'text', scope=other_scope)
    other_app = FastAPI()
    other_app.include_router(deck_router(store, other_scope, DeckViews(store, other_scope)))
    other = TestClient(other_app)
    assert client.get('/apply-deck/2/detail').json()['answers']['story']['value'] != value
    assert other.get('/apply-deck/1/detail').json()['answers']['story']['value'] != value

    client.post('/apply-deck/1/decision', json={
        'action': 'save', 'version': 1, 'edits': {'story': value},
    }).raise_for_status()
    add_card(store, 3, later, 'text')
    for finder_id in (2, 3):
        answer = client.get(f'/apply-deck/{finder_id}/detail').json()['answers']['story']
        assert answer['value'] == value and answer['needs_review']
    assert other.get('/apply-deck/1/detail').json()['answers']['story']['value'] != value
    other_value = 'I only managed inventory updates.' if 'implementations' in original else 'Beginner'
    other.post('/apply-deck/1/decision', json={
        'action': 'save', 'version': 1, 'edits': {'story': other_value},
    }).raise_for_status()
    add_card(store, 3, original, 'text', scope=other_scope)
    assert other.get('/apply-deck/3/detail').json()['answers']['story']['value'] == other_value
    assert client.get('/apply-deck/3/detail').json()['answers']['story']['value'] == value
    assert store.usage(LOCAL_SCOPE) == {'actual': 0, 'held': 0}
    assert not store.runs(LOCAL_SCOPE)
    assert not store.all(LOCAL_SCOPE, 'submission_attempt')


@pytest.mark.parametrize('label', [
    'Which of our implementations have you managed?',
    'How familiar are you with the company?',
    'Have you already worked with the team?',
    'What type of implementations have you primarily managed?',
])
def test_answer_memory_keeps_company_specific_text_on_its_application(client, label):
    store = client.app.state.store
    add_card(store, 1, label, 'text')
    add_card(store, 2, label, 'text')
    add_card(store, 3, 'Which kinds of implementations have you mainly led?', 'text')
    value = 'I led a rollout for Studio 1.'
    client.post('/apply-deck/1/decision', json={
        'action': 'save', 'version': 1, 'edits': {'story': value},
    }).raise_for_status()
    assert client.get('/apply-deck/1/detail').json()['answers']['story']['value'] == value
    for finder_id in (2, 3):
        assert client.get(f'/apply-deck/{finder_id}/detail').json()['answers']['story']['value'] != value


def test_company_familiarity_choice_stays_with_the_application(client):
    store = client.app.state.store
    label = 'How familiar are you with the company?'
    options = [dict(label='Very familiar', value='very'), dict(label='Unfamiliar', value='none')]
    add_card(store, 1, label, 'single_select', options=options)
    add_card(store, 2, label, 'single_select', options=options[::-1])
    client.post('/apply-deck/1/decision', json={
        'action': 'save', 'version': 1, 'edits': {'story': 'very'},
    }).raise_for_status()
    assert client.get('/apply-deck/1/detail').json()['answers']['story']['value'] == 'very'
    target = client.get('/apply-deck/2/detail').json()['answers']['story']
    assert target['value'] != 'very' and not target['evidence']


@pytest.mark.parametrize('approved', [False, True])
def test_answer_memory_keeps_older_answers_with_their_source_company(client, approved):
    from career_agent.ats_schema import ApplicationForm
    from career_agent.deck_answers import label_key, response_draft, response_key, saved_screening_answer
    from career_agent.intake_claims import intake_key
    from career_agent.profile_facts import _replace
    from career_agent.store import now

    store = client.app.state.store
    label = 'What type of implementations have you primarily managed?'
    text = 'I led a rollout for Studio 1.'
    for fid in (1, 2):
        add_card(store, fid, label, 'text')
    card = store.get(LOCAL_SCOPE, 'apply_card', 'finder-1')
    field, = ApplicationForm.model_validate(card['form']).fields
    if approved:
        memory = dict(question=label, answer=text, approved_at=now(), finder_id=1)
        store.put(LOCAL_SCOPE, 'apply_answer', label_key(label.lower().rstrip('?')), memory)
        stale = saved_screening_answer(memory, text)
    else:
        key = intake_key(field, card['job'], response_key(field, card['job']))
        with store.db() as db:
            row = _replace(db, LOCAL_SCOPE, dict(category='application', key=key, value=text, quote=text,
                                               source_kind='card_edit', source_ref='finder-1/story', confidence=1.), now())
        stale = response_draft(field, row)
    add_card(store, 2, label, 'text', answers={'story': stale.model_dump()})
    assert client.get('/apply-deck/1/detail').json()['answers']['story']['value'] == text
    assert client.get('/apply-deck/2/detail').json()['answers']['story']['value'] != text


def setup_fill(store, monkeypatch, provider='anthropic'):
    from career_agent.profile_facts import _replace
    from career_agent.store import now

    for key, value in dict(CAREER_CONFIG_ENV_ONLY='1', CAREER_DATA_DIR=str(store.app_path.parent),
                           CAREER_ALLOW_LIVE='1', CAREER_ANSWER_PROVIDER=provider,
                           ANTHROPIC_API_KEY='synthetic', META_MODEL_API_KEY='synthetic',
                           CAREER_RUN_CAP_USD='0.02', CAREER_TOTAL_CAP_USD='1').items():
        monkeypatch.setenv(key, value)
    with store.db() as db:
        for part, value in [('start', '2020-01-01'), ('end', '2024-01-01')]:
            _replace(db, LOCAL_SCOPE, dict(category='experience', key='experience.example.' + part,
                     value=value, source_kind='resume', source_ref='doc', quote=value, confidence=1.), now())
    add_card(store, 2, 'Do you have at least 3 years of work experience?', 'single_select',
             options=[dict(label='Yes', value='y'), dict(label='No', value='n')])


@pytest.mark.parametrize('provider', ['anthropic', 'meta'])
def test_review_verifies_options_and_caches_per_profile_revision(client, monkeypatch, provider):
    from career_agent.answer_provider import Answer as Proposal
    from career_agent.profile_facts import profile_facts

    store = client.app.state.store
    setup_fill(store, monkeypatch, provider)
    calls = []

    def request(name, effort, facts, questions, today, limit, **kwargs):
        calls.append((name, questions[0]['options']))
        ids = [f['id'] for f in facts if f['key'].startswith('experience.example.')]
        return [Proposal(field_id='story', answer='Yes', fact_ids=ids, derived=True)], dict(input_tokens=100, output_tokens=20)

    monkeypatch.setattr('career_agent.answer_fill.request_answers', request)
    assert client.get('/apply-deck/2/detail').json()['draft_pending']
    for _ in range(2):
        client.post('/apply-deck/2/draft-answers').raise_for_status()
        card = client.get('/apply-deck/2/detail').json()
        answer = card['answers']['story']
        assert answer['value'] == 'y' and answer['source'] == 'profile.ai' and len(answer['evidence']) == 2
        assert not card.get('draft_pending')
    assert calls == [(provider, ['Yes', 'No'])]
    assert store.run_cost(LOCAL_SCOPE, card['answer_draft_run_id'])['estimated_usd'] == pytest.approx(
        .000020 if provider == 'anthropic' else .000014)
    store.put(LOCAL_SCOPE, 'settings', 'interview', dict(turns=[dict(message='I prefer remote work.')]))
    refreshed = client.get('/apply-deck/2/detail').json()
    assert refreshed['answers']['story'] == answer
    assert not refreshed.get('draft_pending')
    client.post('/apply-deck/2/draft-answers').raise_for_status()
    assert len(calls) == 1
    end = next(r for r in profile_facts(store, LOCAL_SCOPE) if r['key'] == 'experience.example.end')
    client.delete('/profile/facts/' + end['id']).raise_for_status()
    assert client.get('/apply-deck/2/detail').json()['answers']['story']['value'] is None
    client.post('/apply-deck/2/draft-answers').raise_for_status()
    assert len(calls) == 2
    assert client.get('/apply-deck/2/detail').json()['answers']['story']['value'] is None
    assert not store.all(LOCAL_SCOPE, 'submission_attempt')


def test_background_matching_waits_for_explicit_retry_after_timeout(client, monkeypatch):
    from career_agent.apply_deck import draft_card_answers

    store = client.app.state.store
    setup_fill(store, monkeypatch)
    calls = []

    def timeout(*args, **kwargs):
        calls.append(args[0])
        raise TimeoutError

    monkeypatch.setattr('career_agent.answer_fill.request_answers', timeout)
    for _ in range(3):
        draft_card_answers(store, LOCAL_SCOPE, 2)
    assert calls == ['anthropic']
    draft_card_answers(store, LOCAL_SCOPE, 2, retry_failed=True)
    assert calls == ['anthropic', 'anthropic']


def test_one_private_birth_date_resolves_age_windows_across_cards(client):
    store = client.app.state.store
    for i, years in enumerate((17, 23, 41), 1):
        add_card(store, i, f'Are you or will you be at least {years} years of age within 30 days of this application?',
                 'single_select', options=[dict(label='Yes', value=f'y{i}'), dict(label='No', value=f'n{i}')])
        card = store.get(LOCAL_SCOPE, 'apply_card', f'finder-{i}')
        card['form']['fields'][0]['description'] = 'Select...'
        store.put(LOCAL_SCOPE, 'apply_card', f'finder-{i}', card)
    question, = client.get(FACTS).json()['facts']
    assert question['format'] == 'date' and question['required_count'] == 3
    assert not question.get('job_specific') and not question['can_draft']
    for invalid in ('Yes', '2001-02-29', '2999-01-01'):
        assert save_entries(client, (question, invalid)).status_code == 409
    birthday = f'{date.today().year - 27}-03-15'
    saved = save_entries(client, (question, birthday)).json()
    assert saved['fields'] == 3 and birthday not in str(saved)
    add_card(store, 4, 'Are you 20 years old or older?', 'boolean')
    assert not client.get(FACTS).json()['facts']
    cards = details(client)
    from career_agent.finder.profile import profile_summary

    assert birthday not in json.dumps(profile_summary(store, LOCAL_SCOPE, interview_examples=True))
    assert birthday not in json.dumps(cards)
    assert {c['finder_id']: c['answers']['story']['value'] for c in cards} == {
        1: 'y1', 2: 'y2', 3: 'n3', 4: 'Yes'}
    assert all(not c['missing'] for c in cards)
    birth, = [f for f in client.get('/profile').json()['facts'] if f['key'] == 'identity.date_of_birth']
    assert client.delete('/profile/facts/' + birth['id']).is_success
    assert all(c['answers']['story']['needs_review'] for c in details(client))


@pytest.mark.parametrize('label,birthday,expected', [
    ('Are you at least 27 years old within 30 days?', '2000-01-16', 'Yes'),
    ('Are you at least 27 years old within 30 days?', '2000-01-17', 'No'),
    ('Are you 18 or older?', '2008-12-17', 'Yes'),
    ('Are you 18+?', '2008-12-18', 'No'),
    ('Are you under 18?', '2008-12-18', 'Yes'),
    ('Are you 18 or older and authorized to work?', '2000-01-16', None),
    ('Are you available for at least 18 hours?', '2000-01-16', None),
    ('Are you at least 18 years old?', '2000-02-30', None),
    ('Are you at least 18 years old?', '2030-02-25', None),
])
def test_age_threshold_includes_last_day_and_only_answers_the_age_question(label, birthday, expected):
    from career_agent.deck_age import age_answer

    field = FormField(id='age', name='age', label=label, type='boolean', raw_type='boolean', required=True)
    answer = age_answer(field, birthday, today=date(2026, 12, 17))
    assert (answer.value if answer else None) == expected


@pytest.mark.parametrize('setting', [
    {'date_of_birth': '1999-05-21'},
    {'answers': {'Date of birth': '1999-05-21'}},
])
def test_preexisting_birth_date_is_used_in_initial_draft_and_review(client, setting):
    from career_agent.ats_schema import ApplicationForm
    from career_agent.deck_answers import draft_answers, load_profile

    store = client.app.state.store
    store.app_path.parent.joinpath('apply-profile.json').write_text(json.dumps(setting))
    add_card(store, 1, 'Will you be at least 22 years of age within the next 7 days?', 'boolean')
    card = store.get(LOCAL_SCOPE, 'apply_card', 'finder-1')
    profile, files, cfg = load_profile(store, LOCAL_SCOPE)
    assert '1999-05-21' not in json.dumps(profile)
    answers, _ = draft_answers(store, LOCAL_SCOPE, ApplicationForm.model_validate(card['form']),
                               card['job'], profile, files, cfg)
    assert answers['story'].value == 'Yes' and not answers['story'].needs_review
    assert details(client)[0]['answers']['story']['value'] == 'Yes'


def test_shared_experience_uses_one_answer_across_formatting_and_future_jobs(client):
    store = client.app.state.store
    for i in (1, 2):
        add_card(store, i, 'Do you have experience contacting clients by phone or email?', 'text')
        card = store.get(LOCAL_SCOPE, 'apply_card', f'finder-{i}')
        card['form']['fields'][0].update(description='<p>Explain a scenario' + '.' * (i - 1) + '</p>')
        store.put(LOCAL_SCOPE, 'apply_card', f'finder-{i}', card)
    question, = client.get(FACTS).json()['facts']
    assert question['cards'] == 2 and not question.get('job_specific')
    value = 'I called customers to coordinate installations.'
    assert save_entries(client, (question, value)).json()['fields'] == 2
    assert all(c['answers']['story']['value'] == value and not c['missing'] for c in details(client))


def test_shared_tool_choices_are_mapped_by_label(client):
    store = client.app.state.store
    for i in (1, 2):
        add_card(store, i, 'Which tools have you managed?', 'multi_select',
                 options=[dict(label=name, value=f'{name}-{i}') for name in ('Editor', 'Terminal', 'Browser')])
    question, = client.get(FACTS).json()['facts']
    assert question['format'] == 'multiple' and question['cards'] == 2
    assert save_entries(client, (question, 'Editor\nUnknown')).status_code == 409
    assert save_entries(client, (question, 'Editor\nTerminal')).json()['fields'] == 2
    add_card(store, 3, 'Which tools have you managed?', 'multi_select',
             options=[dict(label=name, value=f'{name}-3') for name in ('Terminal', 'Editor', 'Browser')])
    for card in details(client):
        i = card['finder_id']
        assert card['answers']['story']['value'] == [f'Editor-{i}', f'Terminal-{i}']
        assert not card['missing']


def test_partial_date_is_editable_until_the_candidate_supplies_a_day(client):
    add_card(client.app.state.store, 1, 'What is your ideal start date?', 'date')
    for version, typed, stored, incomplete in ((1, ' jnauary ', 'January', True),
                                                (2, 'January 8, 2029', '2029-01-08', False)):
        client.post('/apply-deck/1/decision', json={
            'action': 'save', 'version': version, 'edits': {'story': typed}}).raise_for_status()
        card = client.get('/apply-deck/1/detail').json()
        assert card['answers']['story']['value'] == stored
        assert card['answers']['story']['needs_review'] is incomplete
        assert bool(card['missing']) is incomplete


def test_unverified_clearance_never_queues_a_model_guess(client, monkeypatch):
    store = client.app.state.store
    setup_fill(store, monkeypatch)
    add_card(store, 2, 'Select a level', 'single_select',
             options=[dict(label='Top Secret', value='ts'), dict(label='Never held a clearance', value='none')])
    card = client.get('/apply-deck/2/detail').json()
    assert not card.get('draft_pending')
    assert card['answers']['story']['value'] is None
    assert card['answers']['story']['needs_review']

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


def test_motivations_are_not_shared_across_employers(client, monkeypatch):
    store = client.app.state.store
    for i in (1, 2):
        add_card(store, i, 'Why this role?')
    assert len(client.get(FACTS).json()['facts']) == 2
    stub_provider(monkeypatch)
    assert client.post(FACTS, json={**BODY, 'raw_thoughts': NOTES}).status_code == 200
    fact, = client.get(FACTS).json()['facts']
    assert fact['finder_id'] == 2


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


def test_process_examples_share_one_gap_and_reuse_only_the_reviewed_wording(client, monkeypatch):
    store = client.app.state.store
    add_card(store, 1, 'Describe a process you improved.')
    add_card(store, 2, 'Tell us about a time you streamlined a process.')
    add_card(store, 3, 'Describe a time you led a team.')
    groups = client.get(FACTS).json()['facts']
    assert [group['count'] for group in groups] == [2, 1]
    notes = 'Automated invoice reports using a tool I built.'
    calls = stub_provider(monkeypatch)
    result = client.post(FACTS, json={**BODY, 'raw_thoughts': notes}).json()
    assert result['suggested_answer'] == PARAGRAPH
    assert not [f for f in client.get('/profile').json()['facts'] if f['quote'] == notes]
    approval = {**BODY, 'confirmation_id': result['confirmation_id']}
    assert client.post(FACTS, json={**approval, 'finder_id': 2}).status_code == 409
    assert client.post(FACTS, json=approval).json() == {'answer': PARAGRAPH}
    assert len(calls) == 2
    fact, = [f for f in client.get('/profile').json()['facts'] if f['quote'] == notes]
    assert fact['value'] == PARAGRAPH
    assert client.get(FACTS).json()['facts'][0]['companies'] == ['Studio 3']
    answer = client.get('/apply-deck/2/detail').json()['answers']['story']
    assert answer['value'] == PARAGRAPH
    assert answer['memory']['family'] == 'behavioral.improvement'
    assert fact['id'] in answer['memory']['evidence_ids']


def test_notes_can_be_saved_verbatim_after_condensation_failure(client, monkeypatch):
    calls = stub_provider(monkeypatch, verdict='unsupported')
    notes = {**BODY, 'raw_thoughts': NOTES}
    assert client.post(FACTS, json=notes).status_code == 409
    count = len(calls)
    assert client.post(FACTS, json={**notes, 'save_original': True}).json() == {'answer': NOTES}
    assert len(calls) == count
    assert details(client)[0]['answers']['story']['value'] == NOTES


def test_replacing_identical_evidence_requires_fresh_review(client):
    draft = client.get(FACTS).json()['facts'][0]['drafts'][0]
    assert client.post(FACTS, json={**BODY, 'choice': draft}).is_success
    card, = details(client)
    fact = next(f for f in client.get('/profile').json()['facts'] if f['quote'] == draft)
    for text in ['I tested the tool.', draft]:
        assert client.patch('/profile/facts/' + fact['id'], json={'answer': text}).is_success
        fact = next(f for f in client.get('/profile').json()['facts'] if f['value'] == text and f['status'] == 'active')
    current, = details(client)
    assert current['answers']['story']['value'] == draft
    assert current['review_snapshot'] != card['review_snapshot']
    decision = dict(action='save', version=card['version'], reviewed_snapshot=card['review_snapshot'])
    assert client.post('/apply-deck/1/decision', json=decision).status_code == 409


def test_experience_suggestion_stays_out_of_controls_until_confirmed(client):
    from career_agent.deck_answers import remember_answer
    from career_agent.store import now

    store = client.app.state.store
    old = FormField(id='time', name='time', label='How many years of professional experience do you have with Python?',
                    type='text', raw_type='text', required=True)
    with store.db() as db:
        remember_answer(db, LOCAL_SCOPE, old, dict(company='Studio', url='https://example.invalid/one'), '3',
                        finder_id=9, stamp=now())
    add_card(store, 1, 'Have you used Python?', 'single_select',
             options=[dict(label='No', value='n'), dict(label='Yes', value='y')])
    fact, = client.get(FACTS).json()['facts']
    assert fact['suggested_answer'] == 'Yes' and fact['resolution'] == 'confirm'
    card, = details(client)
    assert card['answers']['story']['value'] is None and card['missing']
    assert client.post(FACTS, json={**BODY, 'choice': 'Yes'}).is_success
    assert details(client)[0]['answers']['story']['value'] == 'y'


def test_reopening_prepared_cards_replaces_stale_contact_only(client):
    store = client.app.state.store
    for i, source in enumerate(('profile.email', 'job_answer'), 1):
        add_card(store, i, 'Email', 'email', answers={'story': Answer(
            value='original@example.invalid', source=source, needs_review=False).model_dump()})
    assert client.post('/profile/onboarding/answers', json={
        'question_id':'email', 'answer':'changed@example.org'}).is_success
    values = {c['finder_id']: c['answers']['story']['value'] for c in details(client)}
    assert values == {1:'changed@example.org', 2:'original@example.invalid'}


def test_unrestricted_interview_choice_resolves_two_controls_with_one_answer(client):
    store = client.app.state.store
    for i, label, kind, options in [
        (1, 'Are you authorized to work without restriction in the United States?', 'single_select',
         [dict(label='Yes', value='y'), dict(label='No', value='n')]),
        (2, 'Are you legally authorized to work in the United States for any employer without any restrictions?',
         'boolean', []),
    ]:
        add_card(store, i, label, kind, options)
        card = store.get(LOCAL_SCOPE, 'apply_card', f'finder-{i}')
        card['form']['country'] = 'United States'
        store.put(LOCAL_SCOPE, 'apply_card', f'finder-{i}', card)
    fact, = client.get(FACTS).json()['facts']
    assert fact['count'] == 2
    assert client.post(FACTS, json={**BODY, 'choice': 'No'}).is_success
    assert not client.get(FACTS).json()['facts']
    assert {c['finder_id']: (c['status'], c['answers']['story']['value']) for c in details(client)} == {
        1: ('ready', 'n'), 2: ('ready', 'No')}


def test_numeric_gap_reuses_only_the_stated_duration(client):
    store = client.app.state.store
    add_card(store, 1, 'How many years of professional experience do you have with Rust?', 'number')
    add_card(store, 2, 'Years of professional experience using Rust', 'number')
    add_card(store, 3, 'Years of professional experience using Go', 'number')
    first, second = client.get(FACTS).json()['facts']
    assert (first['count'], second['count']) == (2, 1)
    assert client.post(FACTS, json={**BODY, 'raw_thoughts': 'several'}).status_code == 409
    assert client.post(FACTS, json={**BODY, 'raw_thoughts': '2.5'}).is_success
    assert {c['finder_id'] for c in details(client) if c['status'] == 'ready'} == {1, 2}


def test_interview_choices_reuse_only_explicit_answers_and_keep_sources(client, monkeypatch):
    calls = stub_provider(monkeypatch)
    store = client.app.state.store
    labels = ['Have you used Copper?', 'Do you have experience with Slate?', 'Have you ever used Jade?']
    for i, label in enumerate(labels + [labels[0]], start=1):
        add_card(store, i, label, 'single_select', options=[
            dict(label='Yes', value=f'y{i}'), dict(label='No', value=f'n{i}')])
    result = client.get(FACTS).json()
    assert len(result['facts']) == 3
    question, = result['interview']
    assert question['label'] == 'Which tools and platforms have you used?'
    assert question['count'] == 4
    assert 'interview' not in client.get(FACTS, params={'finder_id': 1}).json()
    selections = {labels[0]: 'Yes', labels[1]: 'No'}
    answers = [dict(finder_id=f['finder_id'], version=f['version'], field_id=f['field_id'], choice=selections[f['label']])
               for f in question['items'] if f['label'] in selections]
    assert client.post(FACTS + '/choices', json={'answers': answers}).json() == {'saved': 2}
    remaining, = client.get(FACTS).json()['facts']
    assert remaining['label'] == labels[2]
    cards = {c['finder_id']: c for c in details(client)}
    for i, expected in ((1, 'y1'), (2, 'n2'), (4, 'y4')):
        assert cards[i]['status'] == 'ready'
        assert cards[i]['answers']['story']['value'] == expected
    assert cards[3]['status'] == 'needs_you' and not cards[3]['answers']['story']['value']
    facts = client.get('/profile').json()['facts']
    assert {f['source_ref']: f['value'] for f in facts if f['source_kind'] == 'interview'} == selections
    assert calls == []
    assert not store.all(LOCAL_SCOPE, 'apply_answer')
    assert not store.all(LOCAL_SCOPE, 'submission_attempt')


def test_interview_choices_one_version_per_card_and_atomic_validation(client):
    store = client.app.state.store
    add_card(store, 1, 'Have you used Copper?', 'boolean')
    card = store.get(LOCAL_SCOPE, 'apply_card', 'finder-1')
    card['form']['fields'].append({**card['form']['fields'][0], 'id': 'second', 'name': 'second',
                                   'label': 'Have you used Slate?'})
    card['answers']['second'] = Answer().model_dump()
    store.put(LOCAL_SCOPE, 'apply_card', 'finder-1', card)
    first, second = {**BODY, 'choice': 'No'}, {**BODY, 'field_id': 'second', 'choice': 'Yes'}
    before = client.get('/profile').json()
    for invalid in (first, {**second, 'choice': 'Not sure'}, {**second, 'version': 3}):
        assert client.post(FACTS + '/choices', json={'answers': [first, invalid]}).status_code == 409
        assert client.get('/profile').json() == before
    request = {'answers': [first, second]}
    assert client.post(FACTS + '/choices', json=request).status_code == 200
    updated, = details(client)
    assert updated['version'] == 2 and updated['status'] == 'ready'
    assert client.post(FACTS + '/choices', json=request).status_code == 409


def test_interview_groups_distinct_experience_topics_without_sharing_their_answers(client):
    store = client.app.state.store
    labels = ['Do you have experience with retail?', 'Do you have experience within fintech?',
              'Do you have experience as a customer support lead?', 'Do you actively lead client meetings?',
              'Have you used Copper?', 'Have you used Slate?']
    for i, label in enumerate(labels, start=1):
        add_card(store, i, label, 'boolean')
    groups = client.get(FACTS).json()['interview']
    assert {q['label']: {item['label'] for item in q['items']} for q in groups} == {
        'Which industries have you worked in?': set(labels[:2]),
        'What customer-facing work have you done?': set(labels[2:4]),
        'Which tools and platforms have you used?': set(labels[4:]),
    }
    response = client.post(FACTS + '/choices', json={'answers': [
        {**BODY, 'choice': 'Yes'}, {**BODY, 'finder_id': 6, 'choice': 'Yes'}]})
    assert response.status_code == 409
    assert len(client.get(FACTS).json()['facts']) == 6

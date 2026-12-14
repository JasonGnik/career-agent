"""Replay a synthetic application at the model boundary, including conflicting reviews."""
import json
import time
from unittest.mock import Mock

import pytest

from career_agent.ats_schema import FormField
from career_agent.claim_checker import metered_calls
from career_agent.deck_writing import write_materials
from career_agent.providers import ModelReply


POSTING = """About us
Beacon builds reporting tools for teams that maintain industrial equipment.

Responsibilities
- Write automated checks for incoming sensor data from our partner sites.
- Work with customers to investigate missing records and resolve data issues.
- Help teammates understand how to reproduce failures in development environments.

Requirements
- Experience testing software or validating technical data.
- Proficiency in Python and SQL.
- Ability to explain root causes to customers in clear language.
"""

FACT = 'I tested data imports. I wrote Python checks.'
DRAFTS = {
    'work': FACT,
    'tool': 'I used Rust. I wrote Python checks.',
    'scope': 'I owned the project. I tested data imports.',
    'number': 'I tested 900 imports. I wrote Python checks.',
    'citation': 'I tested hardware. I designed sensors.',
}


def replay(name):
    if name == 'draft_apply_answers':
        return {'responses': [
            dict(field_id=key, answer=dict(text=text, fact_ids=['missing' if key == 'citation' else 'test']))
            for key, text in DRAFTS.items()
        ]}
    if name == 'check_atomic_claims_batch':
        lines = ['I tested data imports.', 'I wrote Python checks.', 'I used Rust.',
                 'I wrote Python checks.', 'I owned the project.', 'I tested data imports.']
        return {'units': [
            dict(unit=i, claims=[dict(text=line, basis='candidate', fact_ids=['test'],
                                      types=['ownership' if i == 4 else 'plain'],
                                      reason='No Rust evidence.' if i == 2 else 'Cited import work.',
                                      verdict='unsupported' if i == 2 else 'supported')])
            for i, line in enumerate(lines)
        ]}
    if name == 'recheck_risky_claims':
        return dict(decisions=[dict(index=0, verdict='unsupported', fact_ids=['test'],
                                    reason='Testing does not imply ownership.')])
    assert name == 'check_apply_card'
    return {'supported_indices': list(range(5))}  # Cannot override local or semantic vetoes.


def test_answer_replay(monkeypatch):
    labels = ['What did you test?', 'Which languages did you use?', 'What was your role?',
              'How many imports did you test?', 'Describe your hardware experience.']
    questions = [FormField(id=k, name=k, label=label, type='textarea', raw_type='textarea', required=True)
                 for k, label in zip(DRAFTS, labels, strict=True)]
    calls = []

    def generate(messages, tools, system, **kwargs):
        name = tools[0]['name']
        result = replay(name)
        prompt = system + json.dumps(tools, ensure_ascii=False) + messages[0]['content']
        calls.append((name, len(prompt), len(json.dumps(result))))
        return ModelReply([dict(id=name, type='tool_use', name=name, input=result)])

    monkeypatch.setattr('career_agent.claim_checker.create_provider', lambda *a, **kw: Mock(generate=generate))
    call = metered_calls(Mock(), 'synthetic', 'eval')
    start = time.perf_counter()
    _, answers, citations, flags = write_materials(
        call, dict(company='Beacon', title='QA Engineer', description=POSTING),
        [dict(id='test', key='experience.qa.bullet', quote=FACT)], questions, include_letter=False)
    elapsed = time.perf_counter() - start
    assert not flags and set(answers) == {'work'}
    assert answers['work'].value == FACT and answers['work'].needs_review
    assert answers['work'].evidence[0]['quote'] == FACT
    reasons = {row['target']: row['review_issue'] for row in citations}
    assert 'Rust' in reasons['tool'] and 'ownership' in reasons['scope']
    assert 'number' in reasons['number'] and 'citation' in reasons['citation']
    # Compare prompt size at fixed illustrative rates ($1/$5 per million input/output tokens).
    inputs = sum((size + 3) // 4 for _, size, _ in calls)
    outputs = sum((size + 3) // 4 for _, _, size in calls)
    print(json.dumps(dict(grounded=1, rejected=4, calls=len(calls), input_tokens_est=inputs,
                          output_tokens_est=outputs, usd_est=(inputs + 5 * outputs) / 1e6,
                          replay_ms=round(elapsed * 1000, 2), stages=calls)))
    assert len(calls) == 4 and inputs <= 6500 and outputs <= 500


@pytest.mark.parametrize('letter', [False, True])
def test_prohibited_drafting_spends_nothing(letter):
    call = Mock(side_effect=AssertionError('Employer prohibits AI answers'))
    job = dict(company='Beacon', title='QA Engineer', description=POSTING + '\nNo AI-generated answers are permitted.')
    question = FormField(id='work', name='work', label='What did you test?', type='textarea',
                         raw_type='textarea', required=True)
    _, answers, _, flags = write_materials(call, job, [dict(id='test', quote=FACT)], [question], include_letter=letter)
    assert not answers and flags
    call.assert_not_called()


def test_minimal_profile_never_inherits_example_attestations(tmp_path):
    from career_agent.api import LOCAL_SCOPE
    from career_agent.deck_answers import load_profile
    from career_agent.deck_intake import intake, save_intake
    from career_agent.store import Store

    store = Store(tmp_path)
    (tmp_path / 'apply-profile.json').write_text('{"first_name":"Morgan"}')
    save_intake(store, LOCAL_SCOPE, 'email', 'morgan@example.invalid')
    profile, _, cfg = load_profile(store, LOCAL_SCOPE)
    assert profile['first_name'] == 'Morgan' and profile['email'] == 'morgan@example.invalid'
    assert not cfg.previous_employers and not cfg.current_company and not cfg.standard_answers
    assert cfg.needs_sponsorship is None and cfg.work_authorized_us is None
    rows = {row['id']: row['value'] for row in intake(store, LOCAL_SCOPE)['answers']}
    assert not rows['rule:clearance_eligible'] and not rows['rule:travel_amount']

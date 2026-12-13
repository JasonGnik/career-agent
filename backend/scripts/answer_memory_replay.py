"""Offline worker. stdin contains only simulated history, the controls and the clock."""
from datetime import date, datetime
import json
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx


calls = {'network_calls': 0, 'provider_calls': 0}


def forbidden(*args, **kwargs):
    calls['network_calls'] += 1
    raise SystemExit('Offline replay attempted network or live ATS access')


def provider(*args, **kwargs):
    calls['provider_calls'] += 1
    raise SystemExit('Offline replay attempted provider access')


socket.socket.connect = socket.socket.connect_ex = socket.getaddrinfo = forbidden
httpx.Client.send = httpx.AsyncClient.send = forbidden

from career_agent import onboarding, profile_facts
from career_agent.ats_schema import ApplicationForm, FormField
from career_agent.deck_answers import load_profile, answer_memory, draft_answers, remember_answer
from career_agent.deck_facts import missing_facts
from career_agent.finder import queue
from career_agent.finder.backlog import Backlog
from career_agent.finder.options import Selections
from career_agent.store import Store

BASELINE = sys.argv[1] == 'baseline'
CLOCK = datetime.fromisoformat(sys.argv[2])
for path in ('providers.AnthropicProvider', 'openai_provider.OpenAIProvider', 'codex_provider.CodexProvider',
             'codex_provider.ClaudeProvider', 'ats_forms.read_form'):
    patch(f'career_agent.{path}', forbidden if path == 'ats_forms.read_form' else provider).start()


class FrozenDate(date):
    @classmethod
    def today(cls):
        return CLOCK.date()


for module in tuple(sys.modules.values()):
    if getattr(module, '__name__', '').startswith('career_agent.') and getattr(module, 'date', None) is date:
        module.date = FrozenDate


def field(data):
    return FormField(id='primary', name='primary', raw_type=data['type'], required=True, **data)


def job(company, number):
    return dict(company=company, title='Engineer', description='', country='United States',
                url=f'https://job-boards.greenhouse.io/example/jobs/{number}')


def form(posting, question):
    return ApplicationForm(ats='greenhouse', title=posting['title'], board='example',
                           job_id=posting['url'].split('/')[-1], country=posting['country'],
                           apply_url=posting['url'], source_url='', fields=[question])


def onboarding_questions(store, scope):
    if BASELINE:
        return onboarding.questions(onboarding.interview_facts(store, scope))
    facts, memory = onboarding.interview_snapshot(store, scope)
    return onboarding.questions(facts, memory=memory)


def interview(root, scope, case):
    store = Store(root)
    (root/'apply-profile.json').write_text(json.dumps(case['private']))
    settings = Selections(**case['finder'])
    if BASELINE:
        store.put(scope, 'settings', 'finder_criteria', queue.stored_settings(settings))
    else:
        with store.db() as db:
            queue.persist_settings(db, scope, settings)

    onboarding_questions(store, scope)
    if case['correction']:
        profile_facts.record_onboarding_answer(store, scope, 'city', case['correction'])
    prompts = onboarding_questions(store, scope)
    return dict(answers={q['id']: q['answer'] for q in prompts},
                confirmations=[q['id'] for q in prompts if q.get('resolution') == 'confirm'])


def lifecycle(root, scope, case, decline):
    store = Store(root)
    store.put(scope, 'question_bank', 'city', dict(label='City', type='text', options=[], count=3, finder_id=1))
    fact, = profile_facts.record_onboarding_answer(store, scope, 'city', case['original'])
    corrected = profile_facts.edit_fact(store, scope, fact['id'], case['correction'])
    if decline:
        profile_facts.edit_fact(store, scope, corrected['id'])

    def observations():
        with store.db() as db:
            return [list(r) for r in db.execute(
                "SELECT event_key,source_kind FROM answer_observations WHERE scope=? ORDER BY seq", (scope,))]

    store = Store(root)
    before = observations() if not BASELINE else []
    try:
        with store.db() as db:
            profile_facts._replace(db, scope, profile_facts._manual_fact('identity.city','Uncommitted'), CLOCK.isoformat())
            raise InterruptedError()
    except InterruptedError:
        pass
    store = Store(root)
    facts = profile_facts.profile_facts(store, scope)
    prompt = next(q for q in onboarding_questions(store, scope) if q['id'] == 'city')
    return dict(status=prompt.get('resolution'), value=prompt['answer'],
                rolled_back=all(f['value'] != 'Uncommitted' for f in facts),
                replay=BASELINE or (len(before) >= len(facts) and observations() == before))


def groups(store, scope, case):
    Backlog(store, scope)
    filled = []
    profile = load_profile(store, scope, today=CLOCK.date())
    for i, data in enumerate(case['fields'], 1):
        posting = job(f'Employer {i}', i)
        question = field(data)
        answers, _ = draft_answers(store, scope, form(posting, question), posting, *profile)
        answer = answers[question.id]
        if answer.value not in (None, '', []) and not answer.needs_review:
            filled.append(i)
        store.put(scope, 'apply_card', f'finder-{i}', dict(
            finder_id=i, job=posting, form=form(posting, question).model_dump(), status='needs_you', version=1,
            answers={question.id: answer.model_dump()}, letter=''))
    return dict(filled=filled, groups=sorted(sorted(row['finder_id'] for row in group['occurrences'])
                              for group in missing_facts(store, scope)))


def matching(root, scope, case, isolate):
    store = Store(root)
    (root/'apply-profile.json').write_text(json.dumps(case['apply_profile']))
    profile_facts.import_document(store, scope, case['resume_text'].encode(), 'resume.txt', 'resume')
    profile = load_profile(store, scope, today=CLOCK.date())
    initial = profile_facts.profile_facts(store, scope)
    if case['history_status'] == 'complete' and not any(f['category'] == 'experience' for f in initial):
        raise ValueError('Resume produced no work history')

    def persisted():
        with store.db() as db:
            count = db.execute('SELECT count(*) FROM profile_facts WHERE scope=?', (scope,)).fetchone()[0]
            if not BASELINE and isolate:
                count += db.execute('SELECT count(*) FROM answer_observations WHERE scope=?', (scope,)).fetchone()[0]
            return count

    before = persisted()
    region = case.get('country', 'United States')
    owner = scope + '-other' if isolate else scope
    for previous in case['history']:
        with store.db() as db:
            remember_answer(db, owner, field(previous['field']), job(previous['company'], 1),
                            previous['value'], finder_id=1, stamp=CLOCK.isoformat(), country=region)
    allowed = [r['id'] for r in store.all(owner, 'apply_answer')]
    question, posting = field(case['field']), job(case['company'], 2)
    posting['country'] = region
    seen = {}
    if not BASELINE:
        from career_agent.answer_memory import resolve_question

        snapshot = answer_memory(store, scope)
        result = resolve_question(snapshot, question, posting, country=posting['country'])
        seen = dict(state=result.state, value=result.value, retrieved=result.retrieved_ids,
                    evidence=result.evidence_ids, reason=result.reason, revision=result.memory_revision,
                    actual_family=result.family)
    draft, _ = draft_answers(store, scope, form(posting, question), posting, *profile)
    answer = draft[question.id]
    if BASELINE:
        seen = dict(state='resolved' if answer.value else 'ask', value=answer.value)
    if answer.value is not None and answer.needs_review:
        employers = case['apply_profile'].get('previous_employers', [])
        references = {('apply_profile', 'previous_employers', name) for name in employers}
        references.update((f['source_kind'], f['source_ref'], f['quote']) for f in initial
                          if f['source_kind'] in ('resume', 'apply_profile') and
                          f['key'].endswith(('.company', '.current_company', '.recent_company')))
        seen['work_cited'] = bool(answer.evidence) and all(
            (c.get('source_kind'), c.get('source_ref'), c.get('quote')) in references
            for c in answer.evidence)
    return dict(**seen, approvals=allowed, draft=answer.value, needs_review=answer.needs_review,
                persisted=persisted() - before, copied=bool(isolate and store.all(scope, 'apply_answer')))


def replay(root, data):
    cards = Store(root / 'cards')
    results = []
    for i, (suite, case) in enumerate(data):
        scope = case['scope']
        if suite in ('unified_sources', 'first_run_redundancy'):
            result = interview(root / str(i), scope, case)
        elif suite in ('migration_v1', 'forget_and_replay'):
            result = lifecycle(root / str(i), scope, case, suite == 'forget_and_replay')
        elif suite == 'missing_facts':
            result = groups(cards, scope, case)
        else:
            result = matching(root / str(i), scope, case, suite == 'scope_isolation')
        results.append(result)
    return results


with TemporaryDirectory() as tmp:
    if sys.argv[1] == 'performance':
        from answer_memory_performance import measure
        output = measure()
    else:
        output = replay(Path(tmp), json.load(sys.stdin))
    print(json.dumps(dict(results=output, calls=calls), sort_keys=True))

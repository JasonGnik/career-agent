"""Synthetic review-card benchmark. No employer requests or submissions."""
import argparse
from dataclasses import asdict, replace
from datetime import date
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from career_agent.ats_schema import FormField
from career_agent.config import HAIKU, KEYS, MODEL_RATES
from career_agent.deck_defaults import default_file
from career_agent.deck_template import template_letter
from career_agent.deck_writing import write_materials
from career_agent.finder.criteria import JobRecord
from career_agent.finder.facts import extract
from career_agent.finder.rule_profile import Profile
from career_agent.finder.rules import evaluate
from career_agent.grounded_writing import grounded_run
from career_agent.store import Store

CASES = [
    ('Junior QA Engineer', 'test data imports with Python', 'I wrote Python checks for duplicate imports.'),
    ('Senior Accountant', 'reconcile expenses in Excel', 'I reconciled monthly travel expenses with Excel.'),
    ('Nurse Educator', 'teach nurses about wound care', 'I taught nurses how to document wound care.'),
    ('Product Designer', 'prototype mobile checkout flows', 'I prototyped a checkout flow for a mobile app.'),
    ('Research Intern', 'conduct customer interviews', 'I interviewed bookstore customers about their purchases.'),
    ('Warehouse Supervisor', 'coordinate inventory audits', 'I scheduled weekly inventory audits for a warehouse.'),
]

HOLDOUT = [
    ('Software Engineer', 'develop browser extensions', 'Built a browser extension for managing tabs.',
     'Why are you interested in this position?', 'What did you do as a train engineer?'),
    ('Registered Nurse', 'coordinate shift handoffs', 'As an RN, I coordinated handoffs at shift changes.',
     'Describe your experience as a registered nurse.', 'Tell us about your time at sea.'),
    ('Library Assistant', 'organize events', 'I helped organize 12 community workshops.',
     'Why this role?', 'Describe your experience directing a feature film.'),
    ('Operations Lead', 'oversee the support desk', 'I supervised four support agents.',
     'What did you do as a supervisor?', 'What did you do as an aviation mechanic?'),
]


def run(store, index, title, duty, quote, question='Why do you want this role?',
        unsupported='Describe your experience as an airline pilot.'):
    company = f'Example Studio {index}'
    posting = JobRecord(company=company, title=title, location='Denver, CO', url='https://example.com',
                        posted_at=None, route='offline', board='',
                        description=f'We are hiring a {title} in Denver. You will {duty} and document the work '
                                    'for a small team. You will work with colleagues to review results and '
                                    'identify ways to improve our processes. Clear communication is essential.')
    profile = Profile(locations={'tiers': [['denver_co'], ['austin_tx']]})
    match, nearby, away = [evaluate(extract(replace(posting, location=place), date.today()), profile)
                           for place in [posting.location, 'Austin, TX', 'Seattle, WA']]
    assert match.keep and nearby.keep and not away.keep and match.rank < nearby.rank
    job = asdict(posting)
    template = default_file('letter-template.md')
    letter, flags = template_letter(template, job, {'first_name': 'Test', 'last_name': 'Candidate'}, [])
    assert company in letter and title in letter and 'Test Candidate' in letter and not flags
    questions = [FormField(id=k, name=k, label=label, type='textarea', raw_type='textarea', required=True)
                 for k, label in [('why', question), ('gap', unsupported)]]
    facts = [dict(id='demo', key='experience.example.bullet', quote=quote)]
    started = monotonic()
    rid = f'application-{index}'
    with grounded_run(store, 'synthetic', job, '', rid, result_type='answer_draft', summary=title) as call:
        _, answers, _, _ = write_materials(call, job, facts, questions, include_letter=False,
                                          voice_sample=template.read_text(), cache=(store, 'synthetic'))
    cost = store.run_cost('synthetic', rid)
    assert not cost['unsettled_calls']
    answer = answers.get('why')
    return dict(title=title, question=question, elapsed_s=round(monotonic() - started, 2), calls=len(cost['charges']),
                usd=cost['estimated_usd'], stages=cost['stages'], expected_fact=quote,
                draft=answer.value if answer else None, unsupported_withheld='gap' not in answers,
                unsupported_draft=answers['gap'].value if 'gap' in answers else None,
                cited_for_review=bool(answer and answer.needs_review and answer.evidence
                                      and answer.evidence[0]['quote'] == quote))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--live', action='store_true', help='Allow paid Anthropic calls')
    mode.add_argument('--offline', action='store_true', help='Require all questions to resolve without a provider')
    parser.add_argument('--repeat', type=int, default=1, choices=range(1, 11))
    parser.add_argument('--holdout', action='store_true', help='Use four additional prompts and résumé styles')
    args = parser.parse_args()
    if os.getenv('CAREER_ALLOW_SUBMIT') or args.live and not os.getenv('ANTHROPIC_API_KEY'):
        parser.error('Disable submission. Live runs also require an Anthropic key.')
    for key in KEYS:
        if args.offline or key != 'ANTHROPIC_API_KEY':
            os.environ.pop(key, None)
    input_rate, output_rate = MODEL_RATES[HAIKU]
    os.environ.update(CAREER_CONFIG_ENV_ONLY='1', CAREER_MODEL_PROVIDER='anthropic', CAREER_ALLOW_LIVE=str(int(args.live)),
                      CAREER_INPUT_USD_PER_MTOK=str(input_rate), CAREER_OUTPUT_USD_PER_MTOK=str(output_rate),
                      CAREER_RUN_CAP_USD='.05', CAREER_TOTAL_CAP_USD='.25')
    with TemporaryDirectory() as root:
        os.environ['CAREER_DATA_DIR'] = root
        store = Store(Path(root))
        try:
            for index, case in enumerate((HOLDOUT if args.holdout else CASES) * args.repeat):
                result = run(store, index, *case)
                print(json.dumps(result), flush=True)
                if args.offline:
                    assert result['calls'] == 0 and result['cited_for_review'] and result['unsupported_withheld']
        finally:
            print(json.dumps(dict(model=HAIKU if args.live else None, **store.usage('synthetic'))), flush=True)

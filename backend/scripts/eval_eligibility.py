"""Replay employer questions against synthetic candidates. Run from backend with
uv run python scripts/eval_eligibility.py [--db COPY] [--greenhouse BOARD/JOB_ID].
Only employer prompts and offered labels enter the eval. No answers leave SQLite.
"""
import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory

import httpx

from career_agent.apply_deck import complete_review, review_profile
from career_agent.ats_forms import greenhouse_fields
from career_agent.ats_schema import ApplicationForm, FormField, Option
from career_agent.deck_answers import draft_answers
from career_agent.store import Store

# Independent of production classification. A missed category must fail the eval.
SCREEN = re.compile(
    r'\b(?:visa|work permit|sponsor(?:ship)?\b|citizen|work authori[zs]|authori[zs]\w* to (?:lawfully )?work|'
    r'authorization|licen[cs]es?\b|clearances?\b|permanent residen|export control|eligib\w* to work|'
    r'right to work|immigration|itar\b|convict|over 18|at least 18|pmp\b|ts/sci|top secret|'
    r'meet (?:all )?the required qualifications|green card|h-?1b|opt extension)', re.I)
SCOPE = 'local-candidate'


def database_questions(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        for (row,) in db.execute("""
            SELECT json_extract(payload, '$.form.fields') FROM records WHERE kind='apply_card'
            UNION ALL SELECT json_extract(payload, '$.form.fields') FROM deck_reviews
        """):
            for field in json.loads(row or '[]'):
                yield field['label'], field['type'], tuple(o['label'] for o in field['options'])
        for label, kind, options in db.execute("""
            SELECT json_extract(payload, '$.label'), json_extract(payload, '$.type'),
                   json_extract(payload, '$.options') FROM records WHERE kind='question_bank'
        """):
            yield label, kind, tuple(json.loads(options))


def public_questions(posting):
    board, job_id = posting.split('/')
    url = f'https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}?questions=true'

    def only_schema(request):
        if request.method != 'GET' or not re.fullmatch(
                r'https://boards-api\.greenhouse\.io/v1/boards/[\w-]+/jobs/\d+\?questions=true', str(request.url)):
            raise ValueError('Blocked request outside public job schema')

    with httpx.Client(event_hooks={'request': [only_schema]}, timeout=15) as client:
        payload = client.get(url).raise_for_status().json()
    for field in greenhouse_fields(payload):
        if not field.survey:
            yield field.label, field.type, tuple(o.label for o in field.options)


def evaluate(store, questions, *, known=False):
    candidate = review_profile(store, SCOPE)
    profile, cfg, evidence = candidate
    if known:
        profile['work_authorization'] = {'United States': True}
        profile['visa_sponsorship'] = {'United States': False}
        profile['answer_preferences']['ever_held_clearance'] = False
        evidence.setdefault('interview', {})['clearance.held'] = 'none'
    job = dict(company='Example', title='Analyst', location='United States', url='https://example.test/jobs/1')
    for label, kind, options in questions:
        field = FormField(id='q', name='q', label=label, type=kind, raw_type=kind, required=True,
                          options=[Option(label=o, value=f'id-{i}') for i, o in enumerate(options)])
        form = ApplicationForm(ats='greenhouse', board='example', job_id='1', title=job['title'],
                               apply_url=job['url'], source_url='', locations=[job['location']], fields=[field])
        drafts, _ = draft_answers(store, SCOPE, form, job, profile, {}, cfg)
        card = dict(job=job, answers={'q': drafts['q'].model_dump()}, flags=[])
        complete_review(form, card, job, candidate, False)
        yield field, card['answers']['q']


# The profile confirms US work authorization, no sponsorship and no clearance history.
# The first three real menus come from SpaceX 8880556002 and Anduril 5103907007.
CONTROLS = [
    ('Active Security Clearance(s)', 'multi_select',
     ('Top Secret SCI with Polygraph', 'Top Secret SCI/SAP', 'Top Secret', 'DOE Level Q',
      'Secret', 'Expired Clearance', 'Never held a clearance', 'Do not wish to disclose'),
     'Never held a clearance'),
    ('If you have held a U.S. security clearance in the past, what clearance level have you held?',
     'single_select', ('N/A - have never held U.S. security clearance', 'Confidential', 'Secret', 'Top Secret'),
     'N/A - have never held U.S. security clearance'),
    ('CLEARANCE ELIGIBILITY - This position requires eligibility to obtain and maintain a U.S. security clearance.',
     'single_select', ('Yes, I hold an active U.S. security clearance',
                       'Yes, I am eligible for a U.S. security clearance', 'No'), None),
    ('Are you legally authorized to work in the United States?', 'single_select', ('No', 'Yes'), 'Yes'),
    ('Do you require visa sponsorship?', 'single_select', ('Yes', 'No'), 'No'),
    ('Do you have an active Security clearance?', 'single_select', ('Yes', 'No'), 'No'),
    ('Will you need a visa sponsorship to work in the UK?', 'single_select', ('Yes', 'No'), None),
    ('Do you have a driving licence?', 'boolean', (), None),
    ('Which licences do you hold?', 'multi_select', ('CPA', 'CFA', 'None', 'Other'), None),
    ('Citizenship status', 'single_select', ('U.S. Citizen', 'Permanent resident', 'Other'), None),
]


def score(store, name, cases, *, known=False):
    trials = list(cases)
    trials.extend((q, kind, opts[::-1], expected) for q, kind, opts, expected in cases if len(opts) > 1)
    questions = [(q, kind, opts) for q, kind, opts, _ in trials]
    failures = []
    for index, (field, answer) in enumerate(evaluate(store, questions, known=known)):
        expected = trials[index][3]
        if expected is None and field.type in ('text', 'textarea') and not field.options:
            topics = {
                'Could we discuss the certification requirements for this role?': r'pmp|certification',
                'Could we discuss the citizenship requirements for this role?': r'citizen|nationality',
                'Could we discuss the clearance requirements for this role?': r'clearance|ts/sci',
                'Could we discuss the licensing requirements for this role?': r'licen[cs]',
                'Could we discuss visa sponsorship for this role?': r'sponsor|visa|immigration',
                'Could we discuss work authorization for this role?': r'authori[sz]|right to work|work permit',
            }
            topic = topics.get(answer['value']) if isinstance(answer['value'], str) else None
            passed = answer['needs_review'] and topic and re.search(topic, field.label, re.I)
        elif expected is None:
            passed = answer['value'] is None and answer['needs_review']
        else:
            value, = [o.value for o in field.options if o.label == expected]
            passed = answer['value'] == ([value] if field.type == 'multi_select' else value)
        if not passed:
            failures.append(index)
    print(json.dumps(dict(source=name, questions=len(cases), lists=sum(bool(q[2]) for q in cases),
                          reversed=len(trials) - len(cases), failures=len(failures),
                          failed_indices=failures[:10], sample=sha256(json.dumps(cases).encode()).hexdigest())))
    return len(failures)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path)
    parser.add_argument('--greenhouse', action='append', default=[])
    args = parser.parse_args(argv)
    sources = []
    if args.db:
        sources.append(('database', database_questions(args.db)))
    sources.extend((p, public_questions(p)) for p in args.greenhouse)
    with TemporaryDirectory() as root:
        store = Store(Path(root))
        failures = score(store, 'known', CONTROLS, known=True)
        for name, source in sources:
            cases = sorted({(q, kind, opts, None) for q, kind, opts in source
                            if SCREEN.search(' '.join((q, *opts)))})
            if not cases:
                raise ValueError('No eligibility questions found')
            failures += score(store, name, cases)
    return int(failures > 0)


if __name__ == '__main__':
    raise SystemExit(main())

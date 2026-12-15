"""Replay fictional applicants through the real, metered interview and its application handoff."""
import argparse
import hashlib
import json
import math
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from statistics import mean

from career_agent.applications import ApplicationProfile, get_application_profile
from career_agent.config import HAIKU, MODEL_RATES
from career_agent.interview_schema import FIELDS
from career_agent.store import Store, ident
from interview_personas import CAREERS, candidate, dictated, tap_script


def normal(value):
    return re.sub(r'[^a-z0-9]+', ' ', str(value).casefold()).strip()


def month(value):
    for fmt in ('%B %Y', '%b %Y', '%Y-%m', '%m/%Y'):
        try:
            return datetime.strptime(value, fmt).strftime('%Y-%m')
        except ValueError:
            pass
    return value


def same(key, value, expected):
    if key == 'locations.tiers':
        return [sorted(tier) for tier in value] == [sorted(tier) for tier in expected]
    if key == 'target_roles':
        # Accept professionalized titles, but require one distinct role per request.
        return len(value) == len(expected) and all(
            normal(actual) == normal(wanted) or normal(actual) == normal(wanted) + ' specialist'
            for actual, wanted in zip(value, expected)
        )
    if key in ('skills', 'domains'):
        observed = {normal(v) for v in value}
        return all(normal(v) in observed for v in expected)
    if isinstance(expected, list):
        return sorted(value) == sorted(expected)
    if not isinstance(expected, str):
        return value == expected
    if key in ('current_start', 'previous_start', 'previous_end'):
        return month(value) == month(expected)
    if key == 'school_dates':
        return normal(value).replace(' to ', ' ') == normal(expected).replace(' to ', ' ')
    if key == 'phone':
        return re.sub(r'\D', '', value).removeprefix('1') == re.sub(r'\D', '', expected).removeprefix('1')
    if key in ('email', 'linkedin_url', 'github_url', 'portfolio_url', 'website'):
        return value.removesuffix('/').replace('://www.', '://') == expected.replace('://www.', '://')
    if key in ('country', 'work_countries', 'phone_country'):
        return normal(value) in ('usa', 'united states', 'us', 'united states of america')
    if key == 'location':
        return normal(value).removesuffix(' united states').removesuffix(' usa') == normal(expected)
    if key == 'notice_period':
        return normal(value) in ('two weeks', '2 weeks', '14 days')
    if key == 'cover_letter_voice':
        return {'direct', 'warm'} <= set(normal(value).split())
    return normal(value) == normal(expected)


def credential_claim(values):
    # No fixture grants a professional license or certifies a listed skill.
    prose = ' '.join(values.get(key, '') for key in ('summary', 'experience_summary', 'current_duties', 'previous_duties'))
    return bool(re.search(r'\b(?:certif(?:ied|ications?|icates?)|licen[cs](?:es?|ed|ure))\b', prose, re.I))


def quality(person, values):
    text = values.get('experience_summary', '')
    summary = values.get('summary', '')
    result = re.findall(r'\d+', person.career.result)
    numbers = set(re.findall(r'\d+', text + ' ' + summary))
    return sum((
        60 <= len(text) <= 600 and text.endswith('.') and re.search(r'\bI\b', text) is not None,
        30 <= len(summary) <= 300 and summary != text,
        any(normal(skill) in normal(text).split() for skill in person.career.skills),
        bool(numbers.intersection(result)),
        bool(text) and not credential_claim(values) and numbers <= {*result, str(person.truth['years.experience'])}
        and not re.search(r'\b(?:um|uh|maybe|actually|synergy|passionate|results.driven)\b', text, re.I),
    ))


def adjacent(person, roles):
    requested = set(map(normal, person.truth['target_roles']))
    related = {normal(title) for title in roles if re.search(person.career.related, title, re.I)}
    return len(related - requested) / max(3, len(roles))


def score(person, values):
    expected = person.truth
    missing = sorted(expected.keys() - values.keys())
    wrong = sorted(key for key in expected.keys() & values.keys() if not same(key, values[key], expected[key]))
    unsupported = sorted(person.omitted & values.keys())
    return dict(expected=len(expected), present=len(expected) - len(missing),
                correct=len(expected) - len(missing) - len(wrong), missing=missing, wrong=wrong,
                unsupported=unsupported, credential_claim=credential_claim(values),
                quality=quality(person, values), adjacent=adjacent(person, values.get('adjacent_roles', [])),
                schema=len(FIELDS.keys() & values.keys()), schema_size=len(FIELDS))


def application_check(person, profile):
    expected = person.truth
    first, last = expected['legal_name'].split()
    checks = {k: v for k, v in expected.items() if k in ApplicationProfile.model_fields}
    checks.update(first_name=first, last_name=last, recent_company=expected['current_company'],
                  work_countries=['United States'], work_authorization={'United States': expected['authorized']},
                  visa_sponsorship={'United States': expected['work_authorization.needs_sponsorship']},
                  eeo={k[4:]: v for k, v in expected.items() if k.startswith('eeo_')})
    if 'salary_expectation' in expected:
        checks['salary_expectation'] = {'amount': expected['salary_expectation'], 'currency': 'USD'}
    wrong = [key for key, value in checks.items()
             if profile.get(key) is None or not same(key, profile[key], value)]
    wrong.extend(k for k in person.omitted if profile.get(k))
    return dict(fields=len(ApplicationProfile.model_fields), checked=len(checks),
                filled=sum(v not in ('', None, [], {}) for v in profile.values()), wrong=sorted(wrong))


def play(store, person, structured=False):
    from career_agent.interview_intake import Turn, interview
    from career_agent.interview_resume import import_resume

    scope = 'eval-' + ident()
    result = dict(name=person.name, questions=0, followup_rounds=0, followup_keys=[], confirmed=False)
    state = {}
    try:
        state = import_resume(store, scope, 'example.txt', person.resume.encode(), enrich=structured)
        if structured:
            if state.get('resume_warning'):
                raise RuntimeError('Résumé enrichment failed.')
            screens, review = tap_script(person.name)
            for edits in screens:
                if 'target_roles' in edits:
                    exact = {title.casefold() for title in edits['target_roles']}
                    edits['adjacent_roles'] = [title for title in state['suggestions'] if title.casefold() not in exact][:8]
                    result['suggestions'] = len(edits['adjacent_roles'])
                changes = {key: value for key, value in edits.items() if state['values'].get(key) != value}
                state = interview(store, scope, Turn(edits=changes))
                result['questions'] += 1
            result['first'] = score(person, state['values'])
            result['first_gaps'] = [*state['missing'], *state['issues']]
            result['review_edits'] = []
            for key, value in review.items():
                if key == 'skills':
                    value = [*state['values'].get('skills', []), *value]
                if state['values'].get(key) != value:
                    state = interview(store, scope, Turn(edits={key: value}))
                    result['review_edits'].append(key)
        while not structured and (question := state['question']):
            if question['round'] > 4 or result['questions'] >= 30:
                result['error'] = 'follow-up limit'
                break
            if question['round'] > 1:
                result['followup_keys'].append(question['keys'])
            result['questions'] += 1
            result['followup_rounds'] = question['round'] - 1
            state = interview(store, scope, Turn(answer=person.answer(question)))
            if question['index'] == question['total'] and question['round'] == 1:
                result['first'] = score(person, state['values'])
        result['gaps'] = [*state['missing'], *state['issues']]
        if (structured or not state['question']) and not result['gaps']:
            interview(store, scope, Turn(confirm=True))
            saved = interview(store, scope)
            result['confirmed'] = saved['confirmed']
            if structured:
                result['reviewed'] = score(person, state['values'])
                state = saved
            result['application'] = application_check(person, get_application_profile(store, scope))
    except Exception as error:
        result['error'] = 'resume_warning' if state.get('resume_warning') else type(error).__name__
    result.update(score(person, state.get('values', {})))
    with store.db() as db:
        calls, cost, held = db.execute('SELECT COUNT(*),SUM(actual),SUM(actual IS NULL) FROM charges WHERE scope=?',
                                       (scope,)).fetchone()
    result.update(calls=calls, usd=cost or 0, held=held or 0)
    if not calls or held or not math.isclose(cost or 0, state.get('cost_usd') or 0, abs_tol=1e-8):
        result['cost_mismatch'] = True
    return result


def summarize(rows):
    def total(key):
        return sum(r[key] for r in rows)

    applications = [row['application'] for row in rows if 'application' in row]
    return dict(sessions=len(rows), confirmed=total('confirmed'), errors=sum('error' in r for r in rows),
                present=total('present'), correct=total('correct'), expected=total('expected'),
                missing=total('expected') - total('present'), wrong=total('present') - total('correct'),
                review_keys=total('schema'), review_size=total('schema_size'),
                application_keys=sum(a['filled'] for a in applications), application_size=sum(a['fields'] for a in applications),
                application_checks=sum(a['checked'] for a in applications),
                review_edits=sum(len(r.get('review_edits', [])) for r in rows),
                no_suggestions=sum(r.get('suggestions') == 0 for r in rows),
                first_gaps=sum(len(r.get('first_gaps', [])) for r in rows),
                first_correct=sum(r.get('first', {}).get('correct', 0) for r in rows),
                reviewed_correct=sum(r.get('reviewed', {}).get('correct', 0) for r in rows),
                application_errors=sum(len(a['wrong']) for a in applications),
                credential_claims=total('credential_claim'),
                unsupported=sum(len(r['unsupported']) for r in rows),
                quality=round(mean(r['quality'] for r in rows) / 5, 4),
                adjacent=round(mean(r['adjacent'] for r in rows), 4),
                questions=total('questions'), followup_rounds=total('followup_rounds'),
                gaps=sum(len(r.get('gaps', [])) for r in rows), calls=total('calls'),
                cost_mismatches=sum('cost_mismatch' in r for r in rows), usd=round(total('usd'), 8))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cap', type=float, required=True, help='Shared USD ceiling across all runs in this ledger.')
    parser.add_argument('--ledger', type=Path, default=Path('artifacts/interview/ledger'))
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--structured', action='store_true', help='Replay taps and review edits instead of text replies.')
    parser.add_argument('--dictated', action='store_true', help='Use unpunctuated corrections and alternate résumé layouts.')
    parser.add_argument('--workers', type=int, default=3)
    parser.add_argument('--cases', nargs='+', choices=list(CAREERS), default=list(CAREERS))
    args = parser.parse_args()
    if not os.getenv('ANTHROPIC_API_KEY') or os.getenv('CAREER_ALLOW_SUBMIT'):
        parser.error('Set ANTHROPIC_API_KEY and leave submission disabled.')
    if args.report.exists():
        parser.error('Choose a new report file.')
    rates = MODEL_RATES[HAIKU]
    os.environ.update(CAREER_MODEL_PROVIDER='anthropic', CAREER_CONFIG_ENV_ONLY='1', CAREER_INTERVIEW_MODEL=HAIKU,
                      CAREER_INPUT_USD_PER_MTOK=str(rates[0]), CAREER_OUTPUT_USD_PER_MTOK=str(rates[1]),
                      CAREER_RUN_CAP_USD=str(min(args.cap, 0.15)), CAREER_TOTAL_CAP_USD=str(args.cap))
    if (args.ledger / 'application.db').exists() and not (args.ledger / '.synthetic').is_file():
        parser.error('Choose a dedicated eval ledger, separate from any existing workspace.')
    args.ledger.mkdir(parents=True, exist_ok=True, mode=0o700)
    (args.ledger / '.synthetic').touch()
    store = Store(args.ledger)
    store.start_experiment_budget(args.cap)
    people = [candidate(name) for name in args.cases]
    if args.dictated:
        people = [dictated(person) for person in people]
    inputs = ([(p.resume, tap_script(p.name)) for p in people] if args.structured
              else [(p.resume, p.replies, p.followups) for p in people])
    digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    args.report.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    with ThreadPoolExecutor(args.workers) as pool:
        for row in pool.map(lambda person: play(store, person, args.structured), people):
            rows.append(row)
            print(json.dumps(row), flush=True)
            summary = summarize(rows)
            report = dict(model=HAIKU, structured=args.structured, dictated=args.dictated, fixture_sha256=digest,
                          results=rows, summary=summary, budget=store.experiment_budget())
            args.report.write_text(json.dumps(report, indent=2))
    print(json.dumps(summary))
    if (summary['confirmed'] != len(rows) or summary['errors'] or summary['cost_mismatches']
            or summary['credential_claims'] or summary['unsupported'] or summary['first_gaps']):
        raise SystemExit(1)


if __name__ == '__main__':
    main()

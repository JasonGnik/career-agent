"""Offline coverage replay. Pass a private eval directory, never a production workspace."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from career_agent import onboarding
from career_agent.applications import ApplicationProfile
from career_agent.ats_drafting import draft_form
from career_agent.ats_forms import normalize_form
from career_agent.ats_locations import posting_country
from career_agent.ats_schema import parse_posting, required_groups
from career_agent.interview_intake import AUTH
from career_agent.interview_schema import DEFAULTS, build_profile
from career_agent.interview_text import extract


def flatten(criteria):
    fields = {}
    for key, value in criteria.items():
        if isinstance(value, dict):
            fields.update({f'{key}.{name}': item for name, item in value.items()})
        else:
            fields[key] = value
    return fields


def baseline(profile, titles):
    """Replay the old first-run queue without a resume. Skip facts the person didn't supply."""
    titles = {k: v for group in ('job_family', 'place', 'mode') for k, v in titles[group].items()}
    c = profile['criteria']
    auth = c['work_authorization']
    answers = {
        'target_roles': '; '.join(titles[x] for x in c['families']['wanted']),
        'locations': '; '.join(titles[x] for tier in c['locations']['tiers'] for x in tier),
        'workplace_types': '; '.join(titles[x] for x in c['work_modes']),
        'salary_floor': str(c['pay']['minimum_annual_usd']),
        'sponsorship': 'yes' if auth['needs_sponsorship'] else 'no',
    }
    if auth['status'] in AUTH:
        answers['work_authorization'] = 'yes' if AUTH[auth['status']] else 'no'
    queue = [q['id'] for q in onboarding.questions([]) if onboarding.FIRST_RUN[q['id']]]
    facts = []
    for key in queue:
        if key in answers:
            facts.extend(onboarding.answer(facts, key, answers[key]))
    saved = {row['key']: row['value'] for row in facts}
    by_title = {title: key for key, title in titles.items()}
    result = {
        'families.wanted': [by_title[x] for x in saved['criteria.target_roles']],
        'locations.tiers': [[by_title[x] for x in saved['criteria.locations']]],
        'work_modes': ['on_site' if x == 'onsite' else x for x in saved['criteria.remote']],
        'pay.minimum_annual_usd': saved['criteria.salary_floor']['amount'],
        'work_authorization.needs_sponsorship': saved['application.visa_sponsorship.United States'],
    }
    return result, len(queue)


def replies(profile, titles):
    """Simulate a person who uses the labels shown on the chips. No enum IDs in the transcript."""
    c = profile['criteria']
    yield f"Display name {profile['display_name']}. Summary {profile['summary']}"

    def options(group, values):
        return ' and '.join(titles[group][item] for item in values) or 'none'

    families = c['families']
    yield (f"Wanted roles {options('job_family', families['wanted'])}. "
           f"Nearby roles {options('job_family', families['nearby'])}. "
           f"Excluded roles {options('job_family', families['excluded'])}. "
           f"Other roles {titles['unlisted_action'][families['unlisted_action']]}.")

    limits = ' and '.join(f"{titles['job_family'][item['family']]} up to {titles['level'][item['max_level']]}"
                          for item in c['levels'].get('family_limits', []))
    yield (f"Levels {options('level', c['levels']['keep'])}. "
           f"Employment types {options('employment_type', c['employment_types'])}. "
           + (f"Family limits {limits}." if limits else ''))

    years = c['years']
    degree = c['degree']
    yield (f"I have {years['experience']} years of experience. Extra years {years['stretch']}. "
           f"Highest degree {titles['degree_level'][degree['held']]}. "
           f"Accept equivalent experience {'yes' if degree['equivalent_experience_ok'] else 'no'}.")

    tiers = ' then '.join(options('place', tier) for tier in c['locations']['tiers'])
    yield (f"Locations {tiers}. Work modes {options('mode', c['work_modes'])}. "
           f"I need at least ${c['pay']['minimum_annual_usd']:,} a year. "
           f"I can travel up to {c['travel']['cut_above'].split('_')[-1]}%, "
           f"but prefer {c['travel']['rank_lower_above'].split('_')[-1]}%.")

    auth = c['work_authorization']
    status = titles['authorization_status'][auth['status']]
    clearance = c['clearance']
    yield (('I am on OPT. ' if auth['status'] == 'student_visa_opt' else f'I am a {status}. ')
           + ('I need sponsorship. ' if auth['needs_sponsorship'] else 'I do not need sponsorship. ')
           + f"Clearance held {titles['clearance_level'][clearance['held']]}. "
           f"Willing to get clearance {'yes' if clearance['will_obtain'] else 'no'}.")

    yield f"Ranking order {options('rank_key', c['ranking']['order'])}."


def replay(profile, titles, validator):
    expected = flatten(profile['criteria'])
    previous, prompts = baseline(profile, titles)
    before = sum(previous.get(k) == v for k, v in expected.items())
    values = {}
    turns = list(replies(profile, titles))
    for reply in turns:
        values.update(extract(reply))
    supplied = {**DEFAULTS, **values}
    missing = expected.keys() - supplied.keys()
    wrong = {key for key in expected.keys() & supplied.keys() if supplied[key] != expected[key]}
    defaults = (expected.keys() - values.keys()) & DEFAULTS.keys()
    print(f"  Before {before}/{len(expected)} ({prompts} prompts). "
          f"After {len(expected)-len(missing)-len(wrong)}/{len(expected)} "
          f"({len(turns)} replies, {len(defaults)} defaults, {len(missing)} missing).")
    if missing or wrong:
        print('  Missing', sorted(missing), 'Mismatched', sorted(wrong))
        return False
    result = build_profile(supplied, profile_id=profile['profile'])
    validator.validate(result)
    metadata = ('display_name', 'summary', 'profile', 'profile_version')
    mismatched = [k for k in metadata if result[k] != profile[k]]
    if mismatched:
        print('  Metadata mismatch', mismatched)
    return not mismatched and len(turns) < prompts


def complete_interview(profile, titles, validator, forms):
    """Pair each reply with the UI's first pending field. Add synthetic facts only in this run."""
    about, roles, levels, years, location, eligibility, ranking = replies(profile, titles)
    turns = [
        'My name is Casey Example. Email casey@example.test. Phone 312 555 0123. '
        'I live in Chicago. Experience I build tools for small teams. ' + about,
        roles + ' ' + levels, years, location, eligibility,
        'Authorized to work yes. I can start 2028-01-15. I need two weeks of notice. '
        'I am willing to relocate. No non-compete. Current company Example Labs.',
        ranking + ' 100 jobs per week.',
    ]
    # Importing the API also constructs its default app. Keep both stores isolated.
    with TemporaryDirectory() as tmp, patch.dict(os.environ, CAREER_DATA_DIR=tmp,
                                                  CAREER_CONFIG_ENV_ONLY='1', CAREER_ISOLATED_PROFILE='1'):
        from career_agent.api import create_app

        with TestClient(create_app(tmp)) as client:
            state = client.get('/profile/intake').raise_for_status().json()
            for text in turns:
                pending = [*state['issues'], *state['missing']]
                entry = {'text': text, 'focus': pending[0] if pending else None}
                state = client.post('/profile/intake', json=entry).raise_for_status().json()
            if state['missing'] or state['issues']:
                print('  API missing', state['missing'], 'issues', list(state['issues']))
                return False
            client.post('/profile/intake', json={'confirm': True}).raise_for_status()
            saved = client.get('/profile/intake').raise_for_status().json()
            rules = client.get('/finder/criteria?view=selections').raise_for_status().json()['rule_profile']
            if rules != saved['profile']['criteria']:
                print('  Finder did not receive the confirmed criteria.')
                return False
            application = client.get('/profile').raise_for_status().json()['application_profile']
    validator.validate(saved['profile'])
    actual = flatten(saved['profile']['criteria'])
    expected = flatten(profile['criteria'])
    wrong = [key for key in expected if actual.get(key) != expected[key]]
    wrong.extend(k for k in ('display_name', 'summary', 'profile_version') if saved['profile'][k] != profile[k])
    if not saved['confirmed'] or wrong or saved['missing'] or saved['issues']:
        print('  API confirmation failed. Incorrect criteria', wrong)
        return False
    if (saved['values']['picks'], saved['values']['period']) != (100, 'week'):
        print('  API did not preserve review pace.')
        return False
    checks = dict(first_name='Casey', last_name='Example', email='casey@example.test',
                  city='Chicago', current_company='Example Labs', notice_period='2 weeks',
                  start_date='2028-01-15', willing_to_relocate=True, has_restrictive_agreement=False,
                  work_authorization={'United States': True},
                  visa_sponsorship={'United States': expected['work_authorization.needs_sponsorship']})
    gaps = [key for key in checks if application.get(key) != checks[key]]
    if gaps:
        print('  Application handoff failed', gaps)
        return False
    print(f'  API with synthetic extras confirmed and reloaded in {len(turns)} replies + confirmation.')
    print('  ATS with synthetic extras', ats_coverage(application, forms))
    return True


def captured_forms():
    fixtures = Path(__file__).resolve().parents[1] / 'backend' / 'tests' / 'fixtures' / 'ats'
    for site in ('greenhouse', 'lever', 'ashby'):
        for path in sorted((fixtures / site).glob('*.json')):
            raw = json.loads(path.read_text())
            meta = raw['meta']
            posting = parse_posting(meta.get('apply_url') or meta['absolute_url'], board=meta['board'])
            yield normalize_form(posting, raw.get('payload', raw.get('posting')),
                                 raw.get('apply_form_html', raw.get('apply_form_fields')))


def eligibility(criteria):
    """Supply only unambiguous eligibility to the existing offline form drafter."""
    auth = criteria['work_authorization']
    status = auth['status']
    return ApplicationProfile(
        work_authorization={'United States': AUTH[status]} if status in AUTH else {},
        visa_sponsorship={'United States': auth['needs_sponsorship']},
    ).model_dump()


def common_questions(criteria):
    """Assess information sufficiency separately from the ability to fill a specific form."""
    fields = flatten(criteria)
    status = fields['work_authorization.status']
    questions = {
        'Are you a US citizen?': status in ('us_citizen', 'us_permanent_resident'),
        'Are you authorized to work in the US?': status in AUTH,
        'Will you need US sponsorship?': 'work_authorization.needs_sponsorship' in fields,
        'What is your highest degree?': 'degree.held' in fields,
        'What clearance do you hold?': 'clearance.held' in fields,
        'Will you obtain a clearance?': 'clearance.will_obtain' in fields,
        'How many years of relevant experience do you have?': 'years.experience' in fields,
    }
    # Search settings do not establish personal, employment or consent facts.
    ask = {'legal_name', 'email', 'phone', 'city', 'street_address', 'linkedin_url', 'previous_employers',
           'non_compete', 'salary_expectation', 'start_date', 'notice_period', 'relocation', 'privacy_consent'}
    questions.update({key: False for key in ask})
    catalog = json.loads(onboarding.path.read_text())['questions']
    labels = {item['id']: item['question'] for item in catalog}
    print(f'  Common questions supported by criteria alone {sum(questions.values())}/{len(questions)}')
    for key, supported in sorted(questions.items()):
        print('known' if supported else 'ask', labels.get(key, key))


def ats_coverage(application, forms, details=False):
    answered = required = 0
    for form in forms:
        draft = draft_form(form, application, {}, job={'country': posting_country(form)})
        groups = required_groups(form.fields)
        required += len(groups)
        for group in groups:
            present = any(draft.answers[key].value is not None and not draft.answers[key].needs_review
                          for key in group)
            answered += present
            if details:
                field = next(f for f in form.fields if f.id in group)
                print(form.board, 'ready' if present else 'ask', field.label or field.name)
    return f'{answered}/{required}'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--questions', action='store_true', help='List every required ATS question per person')
    parser.add_argument('--complete', action='store_true', help='Also exercise the API with synthetic extras')
    args = parser.parse_args()
    root = args.directory
    forms = list(captured_forms())
    schema = json.loads((root / 'criteria-schema.json').read_text())
    validator = Draft202012Validator(schema)
    titles = {name: {opt['const']: opt['title'] for opt in group['oneOf']}
              for name, group in schema['$defs'].items()}
    paths = sorted((root / 'profiles').glob('*.json'))
    if not paths or not forms:
        parser.error('No profiles or ATS captures found.')
    passed = True
    for index, path in enumerate(paths, 1):
        profile = json.loads(path.read_text())
        validator.validate(profile)
        print(f'Profile {index:02d}')
        passed &= replay(profile, titles, validator)
        if args.questions:
            common_questions(profile['criteria'])
        print('  ATS from criteria alone', ats_coverage(eligibility(profile['criteria']), forms, args.questions))
        if args.complete:
            passed &= complete_interview(profile, titles, validator, forms)
    if not passed:
        raise SystemExit(1)


if __name__ == '__main__':
    main()

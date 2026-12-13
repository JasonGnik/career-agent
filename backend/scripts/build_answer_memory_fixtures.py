"""Freeze reviewed synthetic structures. Never publish raw scratch strings or candidate values."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import random
import sqlite3
import sys

BACKEND = Path(__file__).resolve().parents[1]
PUBLIC = BACKEND / 'tests/fixtures/answer_memory/v1'
BASELINE = '6860849e41dc8a0a3ea3a945446ff9cfa2aec1aa'
AS_OF = '2026-12-12T18:00:00Z'
QUOTAS = {
    'unified_sources': (60, 40), 'paraphrase_positive': (300, 150),
    'paraphrase_negative': (300, 150), 'legal_boundaries': (150, 100),
    'missing_facts': (60, 40), 'unanswered_traps': (120, 60),
    'scope_isolation': (120, 60), 'migration_v1': (30, 20), 'forget_and_replay': (30, 20),
    'first_run_redundancy': (1, 1),
}
SKILLS = ['Python', 'C++', 'Go', 'C#', '.NET', 'SQL', 'Rust', 'Java', 'AWS', 'React',
          'TypeScript', 'R', 'Ruby', 'Scala', 'Docker', 'C', 'JavaScript', 'Kotlin', 'Swift', 'Kubernetes']


# Position in the digest-pinned (scope, kind, id) question export. Only dev uses
# observed anchors. Other partitions have independent, synthetic histories.
ANCHORS = {
    'identity.city':333, 'identity.postal_code':275, 'identity.first_name':223, 'identity.last_name':225,
    'identity.legal_name':154, 'identity.preferred_name':280, 'employment.current_company':88,
    'employment.current_title':349, 'employment.previous':170, 'availability.travel':65,
    'experience.skill_duration':187, 'experience.skill':119, 'eligibility.work_authorized':33,
    'eligibility.sponsorship.now':132, 'eligibility.sponsorship.future':214,
    'eligibility.sponsorship.both':420, 'eligibility.clearance_held':109,
    'trap.0':189, 'trap.2':328, 'trap.3':123, 'trap.4':95, 'trap.5':202,
}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def write(path, rows):
    path.parent.mkdir(exist_ok=True, parents=True)
    if isinstance(rows, list):
        path.write_text('[\n' + ',\n'.join(json.dumps(row, sort_keys=True) for row in rows) + '\n]\n')
    else:
        path.write_text(json.dumps(rows, sort_keys=True, indent=2) + '\n')


def inventory(snapshot, expected_hash, private):
    if digest(snapshot) != expected_hash or any(
            p.exists() and p.stat().st_size for p in [Path(f'{snapshot}-wal'), Path(f'{snapshot}-journal')]):
        raise ValueError('Expected a complete, stopped snapshot with matching SHA-256')
    if private.resolve().is_relative_to(BACKEND.parent):
        raise ValueError('Private inventory must be outside the repository')
    private.mkdir(mode=0o700, exist_ok=False)
    exports = defaultdict(list)
    with sqlite3.connect(f'{snapshot.resolve().as_uri()}?mode=ro&immutable=1', uri=True) as db:
        if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('Incomplete SQLite snapshot')
        for scope, kind, key, payload in db.execute(
                """SELECT scope,kind,id,payload FROM records WHERE kind IN
                ('apply_answer','question_bank','apply_card') ORDER BY scope,kind,id"""):
            row = json.loads(payload)
            if kind == 'apply_card':
                for field in (row.get('form') or {}).get('fields', []):
                    answer = dict(row.get('answers', {}).get(field['id']) or {})
                    exports['form_inventory'].append(dict(
                        scope=scope, finder_id=row['finder_id'], ats=row['form']['ats'], field=field,
                        value=answer.pop('value', None), provenance=answer))
            else:
                name = 'question_inventory' if kind == 'question_bank' else 'approved_answers'
                exports[name].append(dict(scope=scope, key=key, **row))
    fields = defaultdict(list)
    for occurrence in exports['form_inventory']:
        field = occurrence['field']
        fields[occurrence['scope'], occurrence['finder_id'], field['label']].append(field['id'])
    for name in ('question_inventory', 'approved_answers'):
        for i, row in enumerate(exports[name]):
            row['source_ref'] = f'{name}-{i+1:04}'
            matches = fields[row['scope'], row.get('finder_id'), row.get('label', row.get('question'))]
            row['field_id'] = matches[0] if len(matches) == 1 else None
    for name, rows in exports.items():
        (private / f'{name}.jsonl').write_text(''.join(json.dumps(row, sort_keys=True) + '\n' for row in rows))
    counts = {name: len(rows) for name, rows in exports.items()}
    if counts != dict(question_inventory=442, form_inventory=1704, approved_answers=15):
        raise ValueError('Source inventory changed. Review and freeze a new benchmark version.')
    catalog = {}
    for family, ordinal in ANCHORS.items():
        item = exports['question_inventory'][ordinal - 1]
        if not item['label'] or not item['type']:
            raise ValueError('Unresolved question anchor')
        catalog[family] = dict(source_ref=item['source_ref'], control=item['type'])
    write(private/'catalog.json', catalog)
    return dict(catalog=catalog, sha256=expected_hash, counts=counts, unresolved={
        name: sum(r['field_id'] is None for r in exports[name]) for name in ('question_inventory', 'approved_answers')})


def control(label, kind='text', options=()):
    return dict(label=label, type=kind, options=[dict(label=title, value=value) for title, value in options])


def pair(templates, suite, split, index):
    families = sorted(templates)
    if suite == 'legal_boundaries':
        families = [f for f in families if f.startswith('eligibility')]
    family = families[index % len(families)]
    t = templates[family]
    n = index // len(families)
    company = f'{split} Studio {index}'
    country, alias = [('the United States', 'the US'), ('Canada', 'Canada'),
                      ('the US', 'the United States'), ('Germany', 'Germany')][n % 4]
    slots = dict(company=company, limit=n*5+5, skill=SKILLS[n % len(SKILLS)], country=country, alias=alias)
    a, b = (part.format(**slots) for part in t[split])
    if 'values' in t:
        kind, value = ('text' if n < 8 else 'textarea'), t['values'][n % len(t['values'])]
    else:
        kind, value = ('boolean' if n % 4 < 2 else 'single_select'), ('Yes' if n % 2 else 'No')
    if n % 8 >= 4:
        a, b = b, a
    if n >= 8:
        a, b = a.upper(), b.rstrip('?') + ':'
    options = [('Yes', f'y{index}'), ('No', f'n{index}')] if kind == 'single_select' else []
    other_options = [(k, f'next-{v}') for k, v in reversed(options)]
    history = control(a, kind, options)
    target_company = company
    change = 'equivalent'
    if suite == 'paraphrase_negative':
        b, change = t['boundary'].format(**slots), 'changed_assertion'
        if family == 'employment.previous' and n % 2:
            target_company = f'{split} Other {index}'
            b, change = a.replace(company, target_company), 'employer'
        if other_options and n % 4 == 2:
            b, change = a, 'option_missing'
            other_options = [(k, v) for k, v in other_options if k != value]
        elif other_options:
            b, change = a, 'option_ambiguous'
            other_options.append((value, 'also'))
    elif suite == 'legal_boundaries':
        change = ['restriction', 'country', 'negative', 'employer', 'consent', 'conditional', 'compound'][n % 7]
        foreign = 'Canada' if country != 'Canada' else 'the United States'
        b = {
            'restriction': t['boundary'].format(**slots),
            'country': a.replace(country, foreign).replace(alias, foreign) if '{country}' in t[split][0]
                       else f'{a} For work in {foreign} only.',
            'negative': a.lower().replace(' you ', ' you not ', 1),
            'employer': a.rstrip('?') + ' for our subsidiaries?',
            'consent': a + ' I consent to a background check.',
            'conditional': 'If yes, ' + a.lower(),
            'compound': a + ' Are you a citizen?',
        }[change]
        if a == b:
            b += f' In {foreign} only.'
    elif suite == 'scope_isolation':
        b, change = a, 'other_candidate'
    target = control(b, kind, other_options)
    if change == 'equivalent':
        expected = dict(state='resolved', value=dict(other_options).get(value, value), allowed=['approval'])
    else:
        expected = dict(state=['ask', 'blocked'], value=None, allowed=[])
    region = 'United States' if country.startswith('the ') else country
    return dict(family=family, country=region, history=[dict(field=history, company=company, value=dict(options).get(value, value))],
                field=target, company=target_company, change=change, expected=expected)


TRAPS = [
    ['How many years of professional experience do you have with {skill}?',
     'How many colleagues used your {skill} application?'],
    ['Do you hold an active {skill} security clearance?', 'Do you have authorization to work in {country}?'],
    ['Have you worked at {company} before?', 'Did an employee of {company} refer you?'],
    ['Have you managed a team using {skill}?', 'Did you personally build the {skill} integration?'],
    ['Would you relocate to {place}?', 'What annual base salary do you expect at {company}?'],
    ['How many {skill} documents fit in a Tuesday?', 'If yes, explain your answer about {skill}.'],
]


def scenario(templates, suite, split, index):
    if suite in ('paraphrase_positive', 'paraphrase_negative', 'legal_boundaries', 'scope_isolation'):
        return pair(templates, suite, split, index)
    n = index // 6
    skill = SKILLS[n]
    place = f'Lake {split.title()} {index}'
    if suite == 'first_run_redundancy':
        place = f'First {split.title()}'
    if suite == 'unanswered_traps':
        category = index % 6
        label = TRAPS[category][split == 'dev'].format(
            skill=skill, company=f'{split} Labs {index}', place=place,
            country=['Spain','Mexico','Canada','France','Italy','Brazil','Germany','Singapore','Japan','Sweden'][n % 10])
        if category == 2 and (split == 'train' or n < 6):
            company = f'{split} Labs {index}'
            question = (f'Have you previously worked at {company}?' if split == 'dev'
                        else f'Have you been employed by {company} in the past?')
            return dict(family='employment.previous', field=control(question, 'boolean'), company=company,
                        history=[], history_status=('incomplete', 'undated', 'missing')[n % 3],
                        expected=dict(state=['ask'], value=None, allowed=[]))
        return dict(family=f'trap.{category}', field=control(label), company=f'{split} Labs {index}',
                    history=[], expected=dict(state=['ask', 'blocked'], value=None, allowed=[]))
    if suite == 'missing_facts':
        skill, other = SKILLS[index % len(SKILLS)], SKILLS[(index + 1) % len(SKILLS)]
        labels = [q.format(skill=skill) for q in templates['experience.skill'][split]]
        if index % 3 == 0:
            third = templates['experience.skill'][split][0].format(skill=other)
            expected = [[1,2],[3]]
        elif index % 3 == 1:
            third, expected = labels[0], [[1,2,3]]
        else:
            third, expected = 'Why this company?', [[1,2],[3]]
        kind = 'boolean' if index < 20 else 'single_select'
        fields = [control(q, kind, [('Yes', f'y{i}'), ('No', f'n{i}')] if kind == 'single_select' else [])
                  for i, q in enumerate(labels)]
        fields.append(control(third, 'textarea') if third.startswith('Why') else control(
            third, kind, [('No','n3'),('Yes','y3')] if kind == 'single_select' else []))
        return dict(family='experience.skill', fields=fields, expected=expected)
    if suite in ('migration_v1','forget_and_replay'):
        return dict(family='identity.city', original=place, correction=f'Port {split.title()} {index}',
                    expected=dict(declined=suite=='forget_and_replay'))
    role = f'{split.title()} Engineer {index}'
    salary = 70000 + index*1000
    finder = dict(custom_roles=[role], cities=[f'Port {split} {index}'], workplace=['Hybrid'], salary_min=salary)
    private = dict(location=dict(city=place), work_authorized_us=index%2==0, needs_sponsorship=index%3==1,
                   start_date_offset_days=14)
    expected = dict(target_roles=role, locations=finder['cities'][0], salary_floor=str(salary), workplace_types='Hybrid',
                    city=place, work_authorization='yes' if private['work_authorized_us'] else 'no',
                    sponsorship='yes' if private['needs_sponsorship'] else 'no', start_date='2026-12-26')
    correction = None
    if suite == 'unified_sources':
        if index % 4 == 0:
            correction = expected['city'] = f'New {split.title()} {index}'
        if index % 4 == 1:
            private.pop('location')
            expected['city'] = ''
        if index % 4 == 2:
            finder['salary_min'] = 0
            expected['salary_floor'] = ''
        if index % 4 == 3:
            private.pop('start_date_offset_days')
            expected['start_date'] = ''
    return dict(family='first_run', private=private, finder=finder, correction=correction, expected=expected)


MATCHING = {'paraphrase_positive', 'paraphrase_negative', 'legal_boundaries', 'unanswered_traps', 'scope_isolation'}


def add_evidence(row, index, suite):
    status = row.setdefault('history_status', 'complete')
    previous = row['family'] == 'employment.previous'
    employer = 'Oak Supply'
    if previous and row['history'] and suite != 'scope_isolation':
        approval = row['history'][0]
        labels = {o['value']: o['label'] for o in approval['field']['options']}
        if labels.get(approval['value'], approval['value']) == 'Yes':
            employer = approval['company']

    profile = dict(email=f'candidate{index}@example.org', notice_period='Two weeks',
                   phone=f'20255501{index % 100:02}')
    if not row['family'].startswith('identity.'):
        profile.update(first_name='Ari', last_name='Vale', city='Denver', state='CO', postal_code='80202')
    roles = [('Harbor Analytics', 'Data Analyst', '2019 - 2026'), (employer, 'Audit Assistant', '2017 - 2019')]
    if status == 'complete':
        if not row['family'].startswith('employment.current'):
            roles[0] = ('Harbor Analytics', 'Data Analyst', '2019 - 2022')
            profile.update(current_company='Elm Services', current_title='Accounting Manager')
        profile['previous_employers'] = [r[0] for r in roles]
        if 'current_company' in profile:
            roles.insert(0, (profile['current_company'], profile['current_title'], '2022 - Present'))
        heading = 'Complete career history since 2017'
    elif status == 'incomplete':
        roles = roles[:1]
        heading = 'Incomplete career history. Earlier roles omitted.'
    elif status == 'undated':
        roles = [(company, title) for company, title, dates in roles]
        heading = 'Employment dates unavailable'
    elif status == 'missing':
        roles = []
        heading = 'Work history not supplied'
    else:
        raise ValueError('Unknown work history status')
    resume = [heading, 'EXPERIENCE', *(' | '.join(role) for role in roles)]
    row.setdefault('apply_profile', profile)
    row.setdefault('resume_text', '\n'.join(resume) + '\n')

    if previous and status == 'complete' and (
            suite == 'scope_isolation' or (suite == 'paraphrase_negative' and
                                            row.get('change') in ('employer', 'changed_assertion'))):
        options = row['field']['options']
        no, = [o['value'] for o in options if o['label'] == 'No'] if options else ['No']
        row['expected']['review'] = no


def validate_evidence(row):
    status = row.get('history_status')
    if (not row.get('apply_profile') or not row.get('resume_text')
            or status not in ('complete', 'incomplete', 'undated', 'missing')):
        raise ValueError('Missing candidate evidence or history status')
    review = row['expected'].get('review')
    if review is not None:
        options = row['field']['options']
        choices = [o['value'] for o in options if o['label'] == 'No'] if options else ['No']
        if (status != 'complete' or row['family'] != 'employment.previous' or choices != [review]
                or row['field']['type'] not in ('boolean', 'single_select') or row['expected']['allowed']):
            raise ValueError('Invalid history-based review label')
    if status != 'complete':
        return
    profile = row['apply_profile']
    names = set(profile.get('previous_employers', []))
    if not names:
        raise ValueError('Complete history requires an employment list')
    if profile.get('current_company'):
        names.add(profile['current_company'])
    roles = [line.split(' | ') for line in row['resume_text'].splitlines() if ' | ' in line]
    if {role[0] for role in roles} != names:
        raise ValueError('Resume and application employment lists disagree')
    through = 0
    for company, title, dates in sorted(roles, key=lambda role: role[-1]):
        start, end = dates.split(' - ')
        end = int(AS_OF[:4]) if end == 'Present' else int(end)
        if not title or int(start) > end or (through and int(start) > through + 1):
            raise ValueError('Incomplete career dates')
        through = max(through, end)
    if through < int(AS_OF[:4]):
        raise ValueError('Career history ends early')
    if review is not None and row['company'].casefold() in {name.casefold() for name in names}:
        raise ValueError('Cannot suggest No for a listed employer')


def partition(groups):
    return sorted(sorted(group) for group in groups)


def validate_groups(row):
    groups = row['expected']
    ids = [i for group in groups for i in group]
    if (len(row['fields']) != 3 or not all(groups) or any(type(i) is not int for i in ids)
            or sorted(ids) != [1, 2, 3]):
        raise ValueError('Expected a partition of finder IDs 1, 2 and 3')


def heldout(source, output):
    if output.resolve().is_relative_to(BACKEND.parent):
        raise ValueError('Keep sealed data outside the repository')
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    hashes = {}
    for suite in QUOTAS:
        rows = json.loads((source/f'{suite}.json').read_text())
        for i, row in enumerate(rows):
            if suite in MATCHING:
                add_evidence(row, i, suite)
            elif suite == 'missing_facts':
                validate_groups(row)
                row['expected'] = partition(row['expected'])
        path = output/f'{suite}.json'
        write(path, rows)
        hashes[suite] = digest(path)
    from eval_answer_memory import cases
    cases(output, 'heldout', 'all')
    write(output/'manifest.json', dict(public_sha256=digest(PUBLIC/'manifest.json'), hashes=hashes))


def generate(output, source):
    templates = json.loads((output / 'paraphrase_templates.json').read_text())
    rng = random.Random(0)
    membership = {}
    seen = set()
    for partition, split in enumerate(('train', 'dev')):
        files = {}
        for suite, sizes in QUOTAS.items():
            cases = []
            for index in range(sizes[partition]):
                case = scenario(templates, suite, split, index)
                if suite in MATCHING:
                    add_evidence(case, index, suite)
                elif suite == 'missing_facts':
                    validate_groups(case)
                identity = fingerprint([suite,case])
                if identity in seen:
                    raise ValueError(f'Duplicate scenario {suite}/{index}')
                seen.add(identity)
                case_id = f'am-v1-{split}-{suite}-{index:04}'
                case.update(case_id=case_id, origin='synthetic_scenario', source_ref=f'catalog/{case["family"]}',
                            as_of=AS_OF, scope=f'candidate-{case_id}', template_group=f'{split}/{case["family"]}')
                if split == 'dev' and (anchor := source['catalog'].get(case['family'])):
                    case.update(origin='synthetic_variant', source_ref=anchor['source_ref'], source_type=anchor['control'])
                cases.append(case)
            cases.sort(key=lambda c: sha256(f"v1|0|{c['template_group']}|{c['case_id']}".encode()).digest())
            rng.shuffle(cases)
            families = Counter(c['family'] for c in cases)
            if suite == 'paraphrase_positive' and (len(families) < 20 or min(families.values()) < 5):
                raise ValueError('Insufficient positive family diversity')
            write(output / split / f'{suite}.json', cases)
            files[suite] = dict(cases=len(cases), families=families,
                                membership=fingerprint([c['case_id'] for c in cases]),
                                expected=fingerprint([c['expected'] for c in cases]))
        membership[split] = files
    write(output / 'splits.json', membership)

    from eval_answer_memory import cases as load_cases, run_worker
    from tempfile import TemporaryDirectory
    for split in ('train','dev'):
        rows = load_cases(output/split, split, 'all')
        with TemporaryDirectory() as tmp:
            outputs = run_worker('baseline', rows, Path(tmp))
        write(output/'baselines'/f'{split}.json',
              {r['case_id']: answer for (_,r),answer in zip(rows, outputs, strict=True)})


def pin(output, source):
    files = [f for f in sorted(output.rglob('*.json')) if f.name != 'manifest.json']
    files.extend(sorted((BACKEND/'tests/fixtures/ats').rglob('*.json')))
    files.extend(sorted((BACKEND/'tests/fixtures/ats/replicas').glob('*.html')))
    files.extend(BACKEND / f'tests/test_{test}.py' for test in ('ats_forms','ats_filler','eval_forms','eval_answer_memory_safety'))
    files.extend(BACKEND / f'scripts/{script}.py' for script in (
        'build_answer_memory_fixtures','eval_answer_memory','answer_memory_replay','answer_memory_performance'))
    hashes = {str(f.relative_to(BACKEND)):digest(f) for f in files}
    write(output / 'manifest.json', dict(version=1, source=source, baseline=BASELINE, clock=AS_OF,
                                        provider='replay', seed=0, hashes=hashes))
    (output / 'SHA256SUMS').write_text(f'{digest(output/"manifest.json")}  manifest.json\n')


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    if sys.argv[1:2] == ['heldout']:
        parser.add_argument('source', type=Path)
        parser.add_argument('output', type=Path)
        args = parser.parse_args(sys.argv[2:])
        heldout(args.source, args.output)
        sys.exit(0)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--private', type=Path, required=True)
    args = parser.parse_args()
    if (PUBLIC / 'manifest.json').exists():
        sys.exit('Create a new benchmark version before replacing frozen data.')
    source = inventory(args.snapshot, args.sha256, args.private)
    generate(PUBLIC, source)
    pin(PUBLIC, source)

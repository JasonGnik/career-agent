"""The interview uses dotted paths for edits and the Finder contract for storage."""
import json
from pathlib import Path

from jsonschema import Draft202012Validator

from . import application_intake

SCHEMA = json.loads(Path(__file__).with_name('criteria-schema.json').read_text(encoding='utf-8'))
VALIDATOR = Draft202012Validator(SCHEMA)
LABELS = {
    'locations.tiers': 'Locations', 'work_modes': 'Work modes',
    'travel.cut_above': 'Maximum travel', 'travel.rank_lower_above': 'Prefer travel up to',
    'travel.read_range_as': 'Travel ranges', 'years.experience': 'Years of experience',
    'years.stretch': 'Extra years', 'years.read_range_as': 'Experience ranges',
    'management_experience': 'Management experience', 'skills': 'Skills', 'domains': 'Domains',
    'levels.keep': 'Levels', 'levels.family_limits': 'Family limits',
    'families.wanted': 'Wanted roles', 'families.nearby': 'Nearby roles',
    'families.excluded': 'Excluded roles', 'families.unlisted_action': 'Other roles',
    'pay.minimum_annual_usd': 'Minimum pay',
    'work_authorization.status': 'US work status',
    'work_authorization.needs_sponsorship': 'Need sponsorship',
    'clearance.held': 'Clearance held', 'clearance.will_obtain': 'Willing to get clearance',
    'degree.held': 'Highest degree', 'degree.equivalent_experience_ok': 'Accept equivalent experience',
    'employment_types': 'Employment types', 'posting_age': 'Posting age', 'skip': 'Skip jobs',
    'company_history_tags': 'Company history', 'excluded_companies': 'Excluded companies',
    'ranking.order': 'Ranking order',
}
DEFAULT_RULES = {
    **{key: (False, 'Off unless you select this rule.') for key in application_intake.RULES},
    'draft_unverified': (True, application_intake.RULES['draft_unverified'][1]),
    'address_type': ('Home', 'Use a residential address.'),
    'travel.read_range_as': ('low_end', 'Finder compares the lower end of a travel range with your limit.'),
    'years.read_range_as': ('low_end', 'Use the minimum experience the employer accepts.'),
    'levels.family_limits': ([], 'Use the same levels for every role unless you set exceptions.'),
    'families.nearby': ([], 'Only add adjacent roles you name.'),
    'families.excluded': ([], 'Only exclude roles you name.'),
    'families.unlisted_action': ('keep_ranked_last', 'Finder ranks unlisted roles below nearby matches.'),
    'degree.equivalent_experience_ok': (True, 'Include openings that explicitly accept equivalent experience.'),
    'posting_age': ('d30', 'Focus on recent openings.'),
    'skip': (['declined', 'applied'], 'Skip declined and applied jobs.'),
    'company_history_tags': (['applied_before'], 'Show your application count at this company.'),
    'years.stretch': (2, 'Include postings asking for up to two extra years.'),
    'cover_letters': (True, 'Use your cover letter template.'),
    'cover_letter_voice': ('Direct and professional', 'Writing style for generated letters.'),
    'salary_depends': (False, 'Set this if your expectation depends on the posting.'),
    'adjacent_roles': ([], 'Suggested related searches. Remove any you don’t want.'),
    'excluded_companies': ([], 'Only block companies you name.'),
    'ranking.order': (['family_stance', 'location_tier', 'newer_posting'],
                      'Prioritize the work, then the location, then freshness.'),
}
DEFAULTS = {key: value for key, (value, _) in DEFAULT_RULES.items()}


def criterion(key):
    node = SCHEMA['properties']['criteria']
    for part in key.split('.'):
        node = node['properties'][part]
    return node


def _field(group, label, description, kind='text', **props):
    return dict(group=group, label=label, description=description, kind=kind, options={}, **props)


def _criterion_field(key, group):
    node = criterion(key)
    item = node
    while 'items' in item:
        item = item['items']
    options = {}
    if '$ref' in item:
        definition = SCHEMA['$defs'][item['$ref'].split('/')[-1]]
        options = {o['const']: o['title'] for o in definition['oneOf']}
    kind = {'ranked_groups': 'tiers', 'checkbox_group': 'multi', 'dropdown': 'choice',
            'number': 'number', 'toggle': 'boolean', 'family_table': 'limits',
            'text_chips': 'list', 'ordered_list': 'multi'}[node['x-ui']]
    field = _field(group, LABELS[key], node['description'], kind)
    field['options'] = options
    if kind == 'number':
        field.update(min=node['minimum'], max=node['maximum'], step=node['multipleOf'])
    return field


FIELDS = {
    'legal_name': _field('About you', 'Legal name', 'First and last name for applications.'),
    'email': _field('About you', 'Email', 'Where employers can reach you.'),
    'phone': _field('About you', 'Phone', 'Include your area code.'),
    'city': _field('About you', 'Home city', 'Where you currently live.'),
    'experience_summary': _field('About you', 'Experience', 'Describe your work, skills or projects, or upload a résumé.'),
    'display_name': _field('About you', 'Display name', 'Name on your search profile.'),
    'summary': _field('About you', 'Summary', 'A short note for your profile, up to 300 characters.'),
}
for group, paths in (
    ('Roles', 'families.wanted families.nearby families.excluded families.unlisted_action levels.keep levels.family_limits employment_types'),
    ('Experience', 'years.experience years.stretch years.read_range_as management_experience skills domains '
                   'degree.held degree.equivalent_experience_ok'),
    ('Location and pay', 'locations.tiers work_modes pay.minimum_annual_usd travel.cut_above travel.rank_lower_above travel.read_range_as'),
    ('Eligibility', 'work_authorization.status work_authorization.needs_sponsorship clearance.held clearance.will_obtain'),
    ('Search settings', 'posting_age skip company_history_tags excluded_companies ranking.order'),
):
    for path in paths.split():
        FIELDS[path] = _criterion_field(path, group)

FIELDS.update(
    target_roles=_field('Roles', 'Target titles', 'Every role you want to search for.', 'list'),
    adjacent_roles=_field('Roles', 'Suggested adjacent titles', 'Related searches to include.', 'list'),
    salary_depends=_field('Applications', 'Salary depends on the posting', 'Decide separately for each posting.', 'boolean'),
    authorized=_field('Applications', 'Authorized to work', 'Are you currently authorized to work in the US?', 'boolean'),
    start_date=_field('Applications', 'Start date', 'Earliest available date, YYYY-MM-DD.'),
    notice_period=_field('Applications', 'Notice period', 'How much notice do you need to give?'),
    willing_to_relocate=_field('Applications', 'Willing to relocate', 'Would you move for a role?', 'boolean'),
    has_restrictive_agreement=_field('Applications', 'Restrictive agreement', 'Are you subject to a non-compete or non-solicit?', 'boolean'),
    current_company=_field('Applications', 'Current company', 'Your employer, if any.'),
    salary_expectation=_field('Applications', 'Expected salary', 'Annual USD amount to report to employers, separate from your search minimum.', 'number', min=0, max=10000000, step=1),
    linkedin_url=_field('Applications', 'LinkedIn URL', 'Use your public profile, for example linkedin.com/in/your-name.'),
    application_story=_field('Applications', 'Application example',
                             'Tell me about a rollout, technical problem or workflow you owned. '
                             'What did you do, what tools did you use and what changed?'),
    picks=_field('Review pace', 'Jobs to review', 'I’ll save every match. Choose how many applications to prepare per day or week.', 'number', min=1, max=1000, step=1),
    period=_field('Review pace', 'Review period', 'Choose a daily or weekly target.', 'choice'),
)
FIELDS['travel.read_range_as'].update(options={'low_end': 'Low end'}, description=DEFAULT_RULES['travel.read_range_as'][1])
FIELDS['families.unlisted_action'].update(options={'keep_ranked_last': 'Keep and rank lower'},
                                          description=DEFAULT_RULES['families.unlisted_action'][1])
for key in ('skip', 'company_history_tags'):
    FIELDS[key]['options'] = {k: FIELDS[key]['options'][k] for k in DEFAULTS[key]}
    FIELDS[key]['description'] = DEFAULT_RULES[key][1]
FIELDS.update(application_intake.FIELDS)
FIELDS['period']['options'] = {'day': 'Day', 'week': 'Week'}


def conflicts(values):
    issues = {}
    if values.get('ever_held_clearance') is False and values.get('clearance.held') not in (None, 'none'):
        issues['ever_held_clearance'] = 'Check your clearance history. You listed an active clearance.'
    for keys in [('families.wanted', 'families.nearby', 'families.excluded'), ('locations.tiers',)]:
        seen = set()
        for key in keys:
            lists = values.get(key, []) if key == 'locations.tiers' else [values.get(key, [])]
            for items in lists:
                if seen.intersection(items):
                    issues[key] = 'Choose each option in just one group.'
                seen.update(items)
    if {t.casefold() for t in values.get('target_roles', [])}.intersection(t.casefold() for t in values.get('adjacent_roles', [])):
        issues['adjacent_roles'] = 'Remove titles already in your targets.'
    if values.get('salary_depends') and 'salary_expectation' in values:
        issues['salary_expectation'] = 'Remove the fixed expectation or turn off posting-dependent pay.'
    limits = values.get('levels.family_limits', [])
    if len({item['family'] for item in limits}) != len(limits):
        issues['levels.family_limits'] = 'Choose one ceiling per family.'
    buckets = list(FIELDS['travel.cut_above']['options'])
    maximum = values.get('travel.cut_above')
    preferred = values.get('travel.rank_lower_above')
    if preferred and maximum and buckets.index(preferred) > buckets.index(maximum):
        issues['travel.rank_lower_above'] = 'Preferred travel cannot exceed your maximum.'
    if values.get('families.wanted') == [] and not values.get('families.nearby') and 'target_roles' not in values:
        issues['families.wanted'] = 'Choose at least one wanted or nearby role so Finder can search.'
    if modes := values.get('work_modes'):
        places = [p for tier in values.get('locations.tiers', []) for p in tier]
        remote = [p.startswith('remote_') for p in places]
        if places and 'remote' in modes and not any(remote):
            issues['locations.tiers'] = 'Add Remote (US) or Remote (anywhere) to a tier, or remove Remote from work modes.'
        elif places and 'remote' not in modes and any(remote):
            issues['work_modes'] = 'Enable Remote or remove remote places from your tiers.'
    return issues


def build_profile(values, profile_id='local', version='1.0.0'):
    criteria = {}
    for key in LABELS:
        if key not in values or (key in ('skills', 'domains') and not values[key]):
            continue
        parent, sep, leaf = key.partition('.')
        if sep:
            criteria.setdefault(parent, {})[leaf] = values[key]
        else:
            criteria[parent] = values[key]
    profile = dict(profile=profile_id, profile_version=version, display_name=values.get('display_name'),
                   summary=values.get('summary'), criteria=criteria)
    VALIDATOR.validate(profile)
    if issues := conflicts(values):
        raise ValueError(next(iter(issues.values())))
    return profile
